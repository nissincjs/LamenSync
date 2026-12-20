import os
import sys
import shutil
import select
import logging

from telethon.tl.functions.channels import GetFullChannelRequest
from telethon.tl.functions.messages import GetForumTopicsRequest

from lamensync_core.ui_helpers import Colors, color_supported


def is_forum_chat(client, chat_id):
    """Retorna True/False se o chat e um forum, ou None se nao foi possivel saber.

    No Telethon a flag `forum` fica no objeto Channel (full.chats[0] / entidade),
    nao no ChannelFull. Como reforco, tambem testamos a API de topicos do forum.
    """
    full_obtained = False
    chat = None

    try:
        full = client(GetFullChannelRequest(chat_id))
        chat = full.chats[0] if getattr(full, "chats", None) else None
        full_obtained = chat is not None
        if chat is not None and getattr(chat, "forum", False):
            return True
    except Exception as e:
        logging.error(f"Erro ao obter dados completos do chat: {e}")

    if chat is None:
        try:
            entity = client.get_entity(chat_id)
            if getattr(entity, "forum", False):
                return True
            if not getattr(entity, "megagroup", False) and not getattr(entity, "broadcast", False):
                return False
        except Exception as e:
            logging.error(f"Erro ao obter entidade do chat: {e}")

    # Grupo basico nao tem topicos; nao vale a pena consultar a API.
    if chat is not None and not getattr(chat, "megagroup", False) and not getattr(chat, "broadcast", False):
        return False

    # Fallback: GetForumTopicsRequest so funciona em foruns.
    try:
        channel = client.get_input_entity(chat_id)
    except Exception:
        channel = chat_id
    try:
        client(GetForumTopicsRequest(
            peer=channel,
            offset_date=None,
            offset_id=0,
            offset_topic=0,
            limit=1,
            q=None,
        ))
        return True
    except Exception as e:
        logging.error(f"Chat {chat_id} nao respondeu como forum: {e}")
        return False if full_obtained else None


def list_forum_topics(client, chat_id):
    """Lista todos os topicos de um forum, paginando de 100 em 100."""
    try:
        channel = client.get_input_entity(chat_id)
    except Exception:
        channel = chat_id

    topics = []
    seen = set()
    offset_topic = 0
    offset_id = 0
    offset_date = None

    for _ in range(50):
        try:
            result = client(GetForumTopicsRequest(
                peer=channel,
                offset_date=offset_date,
                offset_id=offset_id,
                offset_topic=offset_topic,
                limit=100,
                q=None,
            ))
        except Exception as e:
            logging.error(f"Erro ao listar topicos do forum: {e}")
            break

        batch = list(getattr(result, "topics", None) or [])
        if not batch:
            break

        added = 0
        for topic in batch:
            tid = getattr(topic, "id", None)
            if tid is None or tid in seen:
                continue
            seen.add(tid)
            if getattr(topic, "hidden", False):
                continue
            title = (getattr(topic, "title", None) or f"Topico {tid}").strip()
            topics.append({
                "id": tid,
                "title": title,
                "pinned": bool(getattr(topic, "pinned", False)),
                "closed": bool(getattr(topic, "closed", False)),
            })
            added += 1

        if len(batch) < 100 or added == 0:
            break

        last = batch[-1]
        offset_topic = getattr(last, "id", 0) or 0
        offset_id = getattr(last, "top_message", 0) or 0
        offset_date = getattr(last, "date", None)

    return topics


class _RawTerminal:
    """Coloca o terminal em modo raw e restaura ao sair."""

    def __init__(self):
        self.fd = None
        self.old_attrs = None

    def __enter__(self):
        if os.name == "posix":
            import termios
            import tty
            self.fd = sys.stdin.fileno()
            self.old_attrs = termios.tcgetattr(self.fd)
            tty.setraw(self.fd)
        sys.stdout.write("\033[?25l")
        sys.stdout.flush()
        return self

    def __exit__(self, exc_type, exc, tb):
        if os.name == "posix" and self.fd is not None and self.old_attrs is not None:
            import termios
            try:
                termios.tcsetattr(self.fd, termios.TCSADRAIN, self.old_attrs)
            except Exception:
                pass
        sys.stdout.write("\033[?25h\033[0m")
        sys.stdout.flush()
        return False


def _read_key():
    """Le uma tecla e normaliza para nomes ('up', 'down', 'enter', 'space', 'esc', ...)."""
    if os.name == "nt":
        import msvcrt
        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):
            ch2 = msvcrt.getwch()
            return {
                "H": "up", "P": "down", "K": "left", "M": "right",
                "G": "home", "O": "end", "I": "pgup", "Q": "pgdn",
            }.get(ch2, "unknown")
        if ch == "\r":
            return "enter"
        if ch == " ":
            return "space"
        if ch == "\x1b":
            return "esc"
        if ch == "\x03":
            raise KeyboardInterrupt
        return ch.lower()

    fd = sys.stdin.fileno()
    ch = os.read(fd, 1)
    if not ch:
        return "esc"
    if ch == b"\x03":
        raise KeyboardInterrupt
    if ch in (b"\r", b"\n"):
        return "enter"
    if ch == b" ":
        return "space"
    if ch == b"\x1b":
        ready, _, _ = select.select([fd], [], [], 0.05)
        if not ready:
            return "esc"
        seq = os.read(fd, 1)
        if seq in (b"[", b"O"):
            ready, _, _ = select.select([fd], [], [], 0.05)
            if not ready:
                return "unknown"
            code = os.read(fd, 1)
            mapping = {b"A": "up", b"B": "down", b"H": "home", b"F": "end"}
            if code in mapping:
                return mapping[code]
            if code in (b"5", b"6"):
                try:
                    os.read(fd, 1)
                except Exception:
                    pass
                return "pgup" if code == b"5" else "pgdn"
            return "unknown"
        if seq == b"\x1b":
            return "esc"
        return "unknown"
    char = ch.decode("utf-8", errors="ignore").lower()
    return char


def _render_selector(topics, cursor, selected, offset, chat_title, visible, message):
    cols = max(40, shutil.get_terminal_size(fallback=(80, 24)).columns)
    lines = []
    lines.append("\033[2J\033[H")
    if color_supported():
        lines.append(f"{Colors.CYAN}{Colors.BOLD}=== SELECIONE OS TÓPICOS ==={Colors.ENDC}")
        if chat_title:
            lines.append(f"{Colors.BLUE}Chat: {chat_title}{Colors.ENDC}")
        lines.append(f"{Colors.GREEN}{len(selected)} selecionado(s){Colors.ENDC}")
    else:
        lines.append("=== SELECIONE OS TOPICOS ===")
        if chat_title:
            lines.append(f"Chat: {chat_title}")
        lines.append(f"{len(selected)} selecionado(s)")
    lines.append("")

    total_items = len(topics) + 1
    end = min(total_items, offset + visible)
    for idx in range(offset, end):
        pointer = ">" if idx == cursor else " "
        if idx < len(topics):
            t = topics[idx]
            box = "[x]" if t["id"] in selected else "[ ]"
            tags = []
            if t.get("pinned"):
                tags.append("fixado")
            if t.get("closed"):
                tags.append("fechado")
            tag_str = f"  ({', '.join(tags)})" if tags else ""
            text = f"{pointer} {box} {t['id']:>10}  {t['title']}{tag_str}"
            max_len = cols - 1
            if len(text) > max_len:
                text = text[:max_len - 3] + "..."
            if idx == cursor and color_supported():
                text = f"{Colors.CYAN}{Colors.BOLD}{text}{Colors.ENDC}"
            lines.append(text)
        else:
            text = f"{pointer} [ Continuar ]  ({len(selected)} selecionado(s))"
            if idx == cursor and color_supported():
                text = f"{Colors.GREEN}{Colors.BOLD}{text}{Colors.ENDC}"
            lines.append(text)

    lines.append("")
    if message:
        if color_supported():
            lines.append(f"{Colors.WARNING}{message}{Colors.ENDC}")
        else:
            lines.append(message)
    lines.append("↑/↓ navegar  •  Enter/Espaço marcar  •  A todos  •  Esc cancelar")
    if offset > 0 or end < total_items:
        lines.append(f"(rolagem: {offset + 1}-{end} de {total_items})")

    # Em modo raw o terminal nao converte \n em \r\n; usamos \r\n explicitamente
    # para evitar o efeito "escadinha" na renderizacao.
    sys.stdout.write("\r\n".join(lines) + "\r\n")
    sys.stdout.flush()


def _choose_topics_fallback(topics):
    print("\nTópicos encontrados:")
    for i, t in enumerate(topics, start=1):
        tags = []
        if t.get("pinned"):
            tags.append("fixado")
        if t.get("closed"):
            tags.append("fechado")
        tag_str = f" ({', '.join(tags)})" if tags else ""
        print(f"  {i:>3} - [ID {t['id']}] {t['title']}{tag_str}")

    while True:
        try:
            raw = input("\nDigite os números dos tópicos (ex.: 1,3,5 ou 2-4), 'todos' ou 'c' para cancelar [Enter = todos]: ").strip()
        except (EOFError, KeyboardInterrupt):
            return None
        if not raw:
            return list(topics)
        low = raw.lower()
        if low in ("c", "cancelar", "q", "esc"):
            return None
        if low in ("todos", "t", "*"):
            return list(topics)

        selected_indexes = set()
        ok = bool(raw)
        for part in raw.replace(";", ",").split(","):
            part = part.strip()
            if not part:
                continue
            if "-" in part:
                bounds = part.split("-", 1)
                if len(bounds) == 2 and bounds[0].strip().isdigit() and bounds[1].strip().isdigit():
                    start, finish = int(bounds[0]), int(bounds[1])
                    if start <= finish and 1 <= start <= len(topics) and 1 <= finish <= len(topics):
                        selected_indexes.update(range(start - 1, finish))
                        continue
                ok = False
                break
            if not part.isdigit():
                ok = False
                break
            num = int(part)
            if num < 1 or num > len(topics):
                ok = False
                break
            selected_indexes.add(num - 1)

        if ok and selected_indexes:
            return [topics[i] for i in sorted(selected_indexes)]
        print("Entrada inválida. Informe números entre 1 e "
              f"{len(topics)}, separados por vírgula.")


def choose_topics(topics, chat_title=None):
    """Menu interativo de selecao multipla. Retorna lista de topicos ou None se cancelado."""
    if not topics:
        return []

    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        chosen = _choose_topics_fallback(topics)
    else:
        chosen = _choose_topics_interactive(topics, chat_title)

    if chosen:
        nomes = ", ".join(f"{t['title']} ({t['id']})" for t in chosen)
        print(f"\nTópicos selecionados ({len(chosen)}): {nomes}")
    elif chosen is None:
        print("\nSeleção de tópicos cancelada.")
    return chosen


def _choose_topics_interactive(topics, chat_title):
    try:
        term_rows = shutil.get_terminal_size(fallback=(80, 24)).lines
    except Exception:
        term_rows = 24
    visible = max(3, min(len(topics) + 1, term_rows - 9))

    cursor = 0
    offset = 0
    selected = set()
    message = ""
    result = None

    with _RawTerminal():
        while True:
            if cursor < offset:
                offset = cursor
            if cursor >= offset + visible:
                offset = cursor - visible + 1
            _render_selector(topics, cursor, selected, offset, chat_title, visible, message)
            message = ""
            key = _read_key()
            total_items = len(topics) + 1

            if key in ("up", "k"):
                cursor = (cursor - 1) % total_items
            elif key in ("down", "j"):
                cursor = (cursor + 1) % total_items
            elif key == "home":
                cursor = 0
            elif key == "end":
                cursor = total_items - 1
            elif key == "pgup":
                cursor = max(0, cursor - visible)
            elif key == "pgdn":
                cursor = min(total_items - 1, cursor + visible)
            elif key in ("enter", "space"):
                if cursor < len(topics):
                    tid = topics[cursor]["id"]
                    if tid in selected:
                        selected.remove(tid)
                    else:
                        selected.add(tid)
                else:
                    if selected:
                        result = [t for t in topics if t["id"] in selected]
                        break
                    message = "Marque pelo menos um tópico antes de continuar."
            elif key == "a":
                if len(selected) == len(topics):
                    selected.clear()
                else:
                    selected = {t["id"] for t in topics}
            elif key in ("esc", "q"):
                result = None
                break
            elif key == "unknown":
                continue
    return result
