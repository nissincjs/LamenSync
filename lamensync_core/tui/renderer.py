import re
import time
import unicodedata

from lamensync_core.updater import get_current_version

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")

COLORS = {
    "cyan": "\033[96m",
    "blue": "\033[94m",
    "green": "\033[92m",
    "yellow": "\033[93m",
    "red": "\033[91m",
    "magenta": "\033[95m",
    "dim": "\033[2m",
    "bold": "\033[1m",
    "reset": "\033[0m",
}


def strip_ansi(text):
    return ANSI_RE.sub("", text or "")


def char_width(ch):
    if unicodedata.combining(ch):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def display_width(text):
    return sum(char_width(c) for c in strip_ansi(text))


def truncate_text(text, width, ellipsis="…"):
    text = strip_ansi(text)
    if display_width(text) <= width:
        return text
    if width <= 0:
        return ""
    if width <= len(ellipsis):
        return text[:width]
    out = []
    used = 0
    limit = width - display_width(ellipsis)
    for ch in text:
        w = char_width(ch)
        if used + w > limit:
            break
        out.append(ch)
        used += w
    return "".join(out) + ellipsis


def pad_text(text, width):
    text = truncate_text(text, width, ellipsis="")
    missing = width - display_width(text)
    return text + (" " * max(0, missing))


def wrap_text(text, width):
    text = strip_ansi(text or "")
    if width <= 1:
        return [text]
    lines = []
    for paragraph in text.split("\n"):
        if paragraph == "":
            lines.append("")
            continue
        words = paragraph.split(" ")
        current = ""
        cur_w = 0
        for word in words:
            ww = display_width(word)
            if cur_w == 0:
                if ww <= width:
                    current = word
                    cur_w = ww
                else:
                    part = ""
                    pw = 0
                    for ch in word:
                        cw = char_width(ch)
                        if pw + cw > width:
                            lines.append(part)
                            part = ch
                            pw = cw
                        else:
                            part += ch
                            pw += cw
                    current = part
                    cur_w = pw
            elif cur_w + 1 + ww <= width:
                current += " " + word
                cur_w += 1 + ww
            else:
                lines.append(current)
                if ww <= width:
                    current = word
                    cur_w = ww
                else:
                    part = ""
                    pw = 0
                    for ch in word:
                        cw = char_width(ch)
                        if pw + cw > width:
                            lines.append(part)
                            part = ch
                            pw = cw
                        else:
                            part += ch
                            pw += cw
                    current = part
                    cur_w = pw
        lines.append(current)
    return lines or [""]


class Renderer:
    def __init__(self, terminal):
        self.t = terminal
        self.messages = []  # list of (text, color)
        self.menu = None    # dict(title, items=[{text,checked}], cursor)
        self.prompt = None  # dict(label, text, mask, hint)
        self.progress_lines = []
        self.transfer_line = None
        self.status_text = ""
        self.footer_text = ""
        self._last_render = 0.0

    def colorize(self, text, color):
        if not color or not self.t.color or color not in COLORS:
            return text
        return f"{COLORS[color]}{text}{COLORS['reset']}"

    def add_message(self, text, color=None, prefix=""):
        if text is None:
            return
        full = f"{prefix}{text}" if prefix else str(text)
        for line in full.split("\n"):
            self.messages.append((line, color))
        if len(self.messages) > 400:
            self.messages = self.messages[-400:]
        self.render()

    def set_status(self, text):
        self.status_text = text or ""
        self.render()

    def set_menu(self, title, items, cursor, footer=None):
        self.menu = {
            "title": title,
            "items": items,
            "cursor": cursor,
        }
        if footer is not None:
            self.footer_text = footer
        self.render()

    def clear_menu(self):
        self.menu = None
        self.render()

    def set_prompt(self, label, text="", mask=False, hint="", footer=None):
        self.prompt = {
            "label": label,
            "text": text,
            "mask": mask,
            "hint": hint,
        }
        if footer is not None:
            self.footer_text = footer
        self.render()

    def clear_prompt(self):
        self.prompt = None
        self.render()

    def set_progress(self, lines, transfer=None):
        self.progress_lines = list(lines or [])
        if transfer is not None:
            self.transfer_line = transfer
        self.render()

    def clear_progress(self):
        self.progress_lines = []
        self.transfer_line = None
        self.render()

    def _sep(self, ch="─", width=None):
        if width is None:
            width, _ = self.t.get_size()
        if not self.t.unicode:
            ch = "-"
        return ch * width

    def _box_chars(self):
        if self.t.unicode:
            return "╭", "╮", "╰", "╯", "│", "─"
        return "+", "+", "+", "+", "|", "-"

    def _box_top(self, title, width):
        tl, tr, bl, br, v, h = self._box_chars()
        title = (title or "").strip()
        if title:
            label = f" {title} "
            max_label = max(0, width - 5)
            if display_width(label) > max_label:
                label = f" {truncate_text(title, max_label - 1)} "
        else:
            label = ""
        # largura = 1(tl) + 1(h) + label + fill + 1(tr)
        fill = max(0, width - 3 - display_width(label))
        return f"{tl}{h}{label}{h * fill}{tr}"

    def _sided_line(self, content, width, border_color="cyan"):
        tl, tr, bl, br, v, h = self._box_chars()
        left = self.colorize(v, border_color)
        right = self.colorize(v, border_color)
        return f"{left} {content} {right}"

    def _box_line(self, content, width):
        inner = max(1, width - 4)
        return self._sided_line(pad_text(content, inner), width)

    def _box_bottom(self, width):
        tl, tr, bl, br, v, h = self._box_chars()
        return f"{bl}{h * max(0, width - 2)}{br}"

    def _render_menu_lines(self, width, max_rows):
        if not self.menu:
            return []
        tl, tr, bl, br, v, h = self._box_chars()
        title = self.menu["title"]
        items = self.menu["items"]
        cursor = self.menu["cursor"]
        inner = max(1, width - 4)
        body_width = max(1, inner - 2)

        total = len(items)
        max_rows = max(4, max_rows)
        if total <= max_rows - 2:
            visible = max(1, total)
            need_scroll = False
        else:
            visible = max(1, max_rows - 3)  # topo + itens + rolagem + base
            need_scroll = True
        if cursor < 0:
            cursor = 0
        if cursor >= total:
            cursor = total - 1
        start = 0
        if cursor >= visible:
            start = cursor - visible + 1
        end = min(total, start + visible)

        lines = [self.colorize(self._box_top(title, width), "cyan")]
        for idx in range(start, end):
            item = items[idx]
            selected = idx == cursor
            text = item.get("text", "")
            checked = item.get("checked", None)
            if item.get("action"):
                body = f"[ {text} ]"
                suffix = item.get("suffix")
                if suffix:
                    body += f"  {suffix}"
            elif checked is None:
                body = f"  {text}"
            else:
                box = "[x]" if checked else "[ ]"
                body = f"{box} {text}"
            body = truncate_text(body, body_width)
            pointer = "❯" if self.t.unicode else ">"
            if not selected:
                pointer = " "
            content = pad_text(f"{pointer} {body}", inner)
            if selected:
                if self.t.color:
                    content = f"\033[7m{content}\033[0m"
                else:
                    content = ">" + content[1:]
            elif self.t.color and (checked is True or item.get("action")):
                content = self.colorize(content, "green")
            lines.append(self._sided_line(content, width))
        if need_scroll:
            scroll_txt = f"... {start + 1}-{end} de {total}"
            lines.append(self.colorize(self._sided_line(pad_text(scroll_txt, inner), width), "dim"))
        lines.append(self.colorize(self._box_bottom(width), "cyan"))
        return lines[:max_rows]

    def _render_prompt_lines(self, width):
        if not self.prompt:
            return []
        tl, tr, bl, br, v, h = self._box_chars()
        inner = max(1, width - 4)
        label = self.prompt["label"]
        text = self.prompt["text"]
        if self.prompt.get("mask"):
            shown = "*" * len(text)
        else:
            shown = text
        cursor = "█" if self.t.unicode else "_"
        full = f" {shown}{cursor}"
        if display_width(full) > inner:
            # mostra o final (rolagem horizontal) mantendo o cursor visivel
            cut = full
            while display_width(cut) > inner and cut:
                cut = cut[1:]
            full = cut
        lines = [
            self.colorize(self._box_top(label, width), "cyan"),
            self._box_line(full, width),
            self.colorize(self._box_bottom(width), "cyan"),
        ]
        hint = self.prompt.get("hint")
        if hint:
            lines.append(self.colorize(truncate_text(hint, width), "dim"))
        return lines

    def _render_frame(self):
        raw_width, height = self.t.get_size()
        if raw_width < 31 or height < 8:
            return self._render_minimal(raw_width, height)
        # Deixa 1 coluna de folga para nao dar auto-wrap na ultima coluna
        width = max(20, raw_width - 1)

        verbose = self.t.unicode
        tl, tr, bl, br, v, h = self._box_chars()
        content_w = max(10, width - 2)

        version = get_current_version()
        title = f"🍜 LamenSync {version}" if verbose else f"LamenSync {version}"
        right = self.status_text or ""
        gap = max(1, width - 1 - display_width(title) - display_width(right))
        header_plain = f" {title}{' ' * gap}{right}"
        header = self.colorize(truncate_text(header_plain, width), "cyan")
        sep = self.colorize(self._sep("─" if verbose else "-", width), "dim")
        footer_plain = self.footer_text or "Enter confirmar • ↑↓ escolher • Esc voltar • Ctrl+C sair"
        if not self.t.unicode:
            footer_plain = footer_plain.replace("•", "|").replace("↑↓", "Up/Down")
        footer = self.colorize(truncate_text(f" {footer_plain}", width), "dim")

        bottom_blocks = []
        if self.prompt:
            bottom_blocks.extend(self._render_prompt_lines(width))
        if self.progress_lines:
            for line in self.progress_lines:
                bottom_blocks.append(self.colorize(truncate_text(line, width - 1), "blue"))
            if self.transfer_line:
                bottom_blocks.append(self.colorize(truncate_text(self.transfer_line, width - 1), "magenta"))
        if self.menu:
            remaining = max(4, height - 2 - len(bottom_blocks) - 2)
            max_menu = max(4, min(len(self.menu["items"]) + 3, remaining // 2 + 3))
            menu_lines = self._render_menu_lines(width, max_menu)
            bottom_blocks.extend(menu_lines)

        # garante que blocos inferiores caibam
        max_bottom = max(2, height - 4)
        if len(bottom_blocks) > max_bottom:
            bottom_blocks = bottom_blocks[-max_bottom:]

        middle_rows = height - 2 - len(bottom_blocks) - 1
        middle_rows = max(1, middle_rows)

        msg_lines = []
        for text, color in self.messages:
            for wrapped in wrap_text(text, content_w):
                msg_lines.append(self.colorize(" " + wrapped, color))
        if len(msg_lines) > middle_rows:
            msg_lines = msg_lines[-middle_rows:]
        else:
            msg_lines = [""] * (middle_rows - len(msg_lines)) + msg_lines

        lines = [header, sep] + msg_lines + bottom_blocks + [footer]
        lines = lines[:height]
        while len(lines) < height:
            lines.append("")
        return lines

    def _render_minimal(self, width, height):
        lines = []
        version = get_current_version()
        lines.append(self.colorize(truncate_text(f"LamenSync {version}", width), "cyan"))
        last_msgs = []
        for text, color in self.messages[-max(1, height - 3):]:
            last_msgs.append(self.colorize(truncate_text(text, width), color))
        lines.extend(last_msgs[-max(1, height - 3):])
        if self.menu:
            title = self.menu["title"]
            lines.append(self.colorize(truncate_text(title, width), "cyan"))
            item = self.menu["items"][self.menu["cursor"]]
            checked = item.get("checked", None)
            if checked is None:
                lines.append(truncate_text("> " + item.get("text", ""), width))
            else:
                lines.append(truncate_text(f"> [{'x' if checked else ' '}] {item.get('text','')}", width))
        if self.prompt:
            last = self.prompt["label"]
            lines.append(truncate_text(f"> {last}", width))
        if self.progress_lines:
            lines.append(truncate_text(self.progress_lines[0], width))
        lines = lines[:height]
        while len(lines) < height:
            lines.append("")
        return lines

    def render(self, force=False):
        # Sempre redesenha: prompts/menus precisam aparecer imediatamente antes
        # de o app bloquear esperando tecla (o throttle antigo escondia a caixa).
        if not self.t.ansi:
            return
        self._last_render = time.time()
        frame = self._render_frame()
        out = "\033[H" + "\r\n".join(line + "\033[K" for line in frame) + "\033[J\033[?25l"
        self.t.write(out)
