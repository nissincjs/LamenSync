import os
import sys
import time
import select
import shutil
import signal
from collections import deque


class Terminal:
    """Camada de terminal universal (POSIX/Termux/Windows) para a TUI."""

    def __init__(self):
        self.is_windows = os.name == "nt"
        self.is_tty = bool(sys.stdin.isatty() and sys.stdout.isatty())
        term = (os.environ.get("TERM") or "").lower()
        self.ansi = self.is_tty and term != "dumb"
        self.unicode = "utf" in (getattr(sys.stdout, "encoding", "") or "").lower()
        self.color = self.ansi and not os.environ.get("NO_COLOR")
        self._fd = None
        self._old_attrs = None
        self._active = False
        self._pending = deque()
        self._leftover = b""

    def get_size(self):
        try:
            size = shutil.get_terminal_size(fallback=(80, 24))
            return max(20, size.columns), max(6, size.lines)
        except Exception:
            return 80, 24

    def enter(self):
        if self._active:
            return
        if self.is_windows:
            try:
                import colorama
                colorama.just_fix_windows_console()
            except Exception:
                pass
        if not self.is_windows:
            import termios
            import tty
            try:
                self._fd = sys.stdin.fileno()
                self._old_attrs = termios.tcgetattr(self._fd)
                tty.setraw(self._fd)
            except Exception:
                self._old_attrs = None
        self._active = True
        if self.ansi:
            self.write("\033[?1049h\033[?25l\033[2J\033[H")

    def leave(self):
        if not self._active:
            return
        if self.ansi:
            self.write("\033[0m\033[?25h\033[?1049l")
        if not self.is_windows and self._fd is not None and self._old_attrs is not None:
            import termios
            try:
                termios.tcsetattr(self._fd, termios.TCSADRAIN, self._old_attrs)
            except Exception:
                pass
        self._active = False

    def write(self, text):
        try:
            sys.stdout.write(text)
            sys.stdout.flush()
        except Exception:
            pass

    def _read_byte(self, timeout=None):
        if self._leftover:
            b = self._leftover[:1]
            self._leftover = self._leftover[1:]
            return b
        if self.is_windows:
            import msvcrt
            end = time.time() + timeout if timeout is not None else None
            while True:
                if msvcrt.kbhit():
                    ch = msvcrt.getwch()
                    return ch
                if end is not None and time.time() >= end:
                    return None
                if timeout == 0:
                    return None
                time.sleep(0.01)
        else:
            fd = sys.stdin.fileno()
            ready, _, _ = select.select([fd], [], [], timeout)
            if not ready:
                return None
            try:
                return os.read(fd, 1)
            except OSError:
                return None

    def _read_exact(self, n, timeout=0.03):
        data = b""
        end = time.time() + timeout
        while len(data) < n:
            remaining = max(0, end - time.time())
            b = self._read_byte(timeout=remaining)
            if b is None:
                break
            data += b if isinstance(b, bytes) else b.encode("utf-8", errors="ignore")
        return data

    def read_key(self, timeout=None):
        """Retorna tecla normalizada ou None em timeout.

        Teclas: 'up','down','left','right','enter','backspace','esc','tab',
        'ctrl+c','ctrl+u','pageup','pagedown','home','end', ou o caractere.
        """
        if self._pending:
            return self._pending.popleft()

        if self.is_windows:
            import msvcrt
            end = time.time() + timeout if timeout is not None else None
            while True:
                if msvcrt.kbhit():
                    ch = msvcrt.getwch()
                    if ch in ("\x00", "\xe0"):
                        ch2 = msvcrt.getwch()
                        return {
                            "H": "up", "P": "down", "K": "left", "M": "right",
                            "G": "home", "O": "end", "I": "pageup", "Q": "pagedown",
                        }.get(ch2, "unknown")
                    if ch == "\r":
                        return "enter"
                    if ch in ("\x08", "\x7f"):
                        return "backspace"
                    if ch == "\x03":
                        return "ctrl+c"
                    if ch == "\x15":
                        return "ctrl+u"
                    if ch == "\x1b":
                        # Windows: seta chega como sequencia ANSI em alguns terminais
                        self._read_escape_windows()
                        if self._pending:
                            return self._pending.popleft()
                        return "esc"
                    if ch == "\t":
                        return "tab"
                    return ch
                if end is not None and time.time() >= end:
                    return None
                if timeout == 0:
                    return None
                time.sleep(0.01)

        b = self._read_byte(timeout=timeout)
        if b is None:
            return None
        if b == b"\x03":
            return "ctrl+c"
        if b == b"\x15":
            return "ctrl+u"
        if b in (b"\r", b"\n"):
            return "enter"
        if b in (b"\x7f", b"\x08"):
            return "backspace"
        if b == b"\t":
            return "tab"
        if b == b"\x1b":
            nxt = self._read_byte(timeout=0.04)
            if nxt is None:
                return "esc"
            if nxt == b"[":
                code = b""
                while len(code) < 12:
                    ch = self._read_byte(timeout=0.03)
                    if ch is None:
                        break
                    code += ch
                    if ch.isalpha() or ch == b"~":
                        break
                seq = code.decode("ascii", errors="ignore")
                mapping = {
                    "A": "up", "B": "down", "C": "right", "D": "left",
                    "H": "home", "F": "end",
                }
                if seq in mapping:
                    return mapping[seq]
                if seq.startswith("5"):
                    return "pageup"
                if seq.startswith("6"):
                    return "pagedown"
                if seq.startswith("3"):
                    return "delete"
                if seq.startswith("200~"):
                    # bracketed paste: le ate ESC[201~
                    pasted = ""
                    buf = b""
                    while True:
                        ch = self._read_byte(timeout=0.1)
                        if ch is None:
                            break
                        buf += ch
                        if buf.endswith(b"\x1b[201~"):
                            pasted = buf[:-6].decode("utf-8", errors="ignore")
                            break
                    if pasted:
                        for c in pasted:
                            self._pending.append(c)
                        if self._pending:
                            return self._pending.popleft()
                return "unknown"
            if nxt == b"O":
                code = self._read_byte(timeout=0.03)
                if code == b"A":
                    return "up"
                if code == b"B":
                    return "down"
                if code == b"C":
                    return "right"
                if code == b"D":
                    return "left"
                if code == b"H":
                    return "home"
                if code == b"F":
                    return "end"
            return "esc"

        # UTF-8 multibyte
        first = b[0]
        if first >= 0xC0:
            needed = 1 if first < 0xE0 else (2 if first < 0xF0 else 3)
            more = self._read_exact(needed, timeout=0.05)
            try:
                return (b + more).decode("utf-8")
            except Exception:
                return "unknown"
        try:
            return b.decode("utf-8")
        except Exception:
            return "unknown"

    def _read_escape_windows(self):
        # No Windows com ANSI, setas chegam como ESC [ A/B/C/D
        ch = self._read_byte(timeout=0.03)
        if ch is None:
            return
        if isinstance(ch, str) and ch == "[":
            code = self._read_byte(timeout=0.03)
            if isinstance(code, str):
                mapping = {"A": "up", "B": "down", "C": "right", "D": "left",
                           "H": "home", "F": "end"}
                if code in mapping:
                    self._pending.append(mapping[code])

    def poll_cancel_key(self):
        """Verifica teclas sem bloquear durante operacoes longas."""
        while True:
            key = self.read_key(timeout=0)
            if key is None:
                return
            if key in ("ctrl+c", "esc"):
                raise KeyboardInterrupt
            if key in ("up", "down", "left", "right", "unknown"):
                continue
            # ignora outras teclas durante execucao
