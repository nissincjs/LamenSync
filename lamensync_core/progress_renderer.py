import sys
import time
import logging

from lamensync_core.time_estimator import format_hms
from lamensync_core.ui_helpers import get_term_cols, color_supported, Colors

_progress_state = None
_drawn = False
_drawn_lines = 0
_transfer = None
_transfer_until = 0.0
_last_nontty_print = 0.0
_ui_sink = None


def set_ui_sink(sink):
    """Define um backend alternativo de UI (ex.: TUI) para progresso/logs."""
    global _ui_sink
    _ui_sink = sink


def _ansi_supported():
    return sys.stdout.isatty() and color_supported()


def _use_unicode():
    encoding = (getattr(sys.stdout, "encoding", None) or "").lower()
    return "utf" in encoding


def _clear_block():
    global _drawn
    if not _drawn:
        return
    if _drawn_lines > 1:
        sys.stdout.write("\r" + f"\033[{_drawn_lines - 1}A" + "\033[J")
    else:
        sys.stdout.write("\r\033[J")
    sys.stdout.flush()
    _drawn = False


def _write_block(lines):
    global _drawn, _drawn_lines
    sys.stdout.write("\n".join(lines))
    sys.stdout.flush()
    _drawn = True
    _drawn_lines = len(lines)


def _redraw_state():
    if _progress_state is not None and sys.stdout.isatty():
        _clear_block()
        _write_block(_build_lines(_progress_state))


def reset_progress():
    """Reseta o estado interno da barra (sem apagar a tela)."""
    global _progress_state, _drawn, _drawn_lines, _transfer, _transfer_until
    _progress_state = None
    _drawn = False
    _drawn_lines = 0
    _transfer = None
    _transfer_until = 0.0


def log_above(text="", color=None):
    """Imprime uma linha de log acima da barra fixa, sem quebra-la."""
    global _drawn
    if _ui_sink is not None:
        _ui_sink.log(text, color)
        return
    if color is not None and color_supported():
        text = f"{color}{text}{Colors.ENDC}"

    if _drawn and sys.stdout.isatty():
        _clear_block()
        print(text)
        _redraw_state()
    else:
        print(text)


def _fmt_num(n):
    try:
        return f"{int(n):,}".replace(",", ".")
    except Exception:
        return str(n)


def _build_lines(state):
    cols = max(20, get_term_cols())
    scanned = state["scanned"]
    total = state["total"]
    cloned = state["cloned"]
    ignored = state["ignored"]
    errors = state["errors"]
    start_ts = state["start_ts"]
    status = state.get("status") or ""
    estimator = state.get("estimator")
    now = time.time()
    elapsed = max(1e-6, now - start_ts)
    rate = scanned / elapsed

    eta_seconds = None
    if estimator and scanned > 0 and total > scanned:
        eta_seconds = estimator.estimate_remaining(total - scanned)
    if eta_seconds is None and rate > 0 and total > scanned:
        eta_seconds = (total - scanned) / rate

    if scanned < 5:
        eta_str = "ETA calculando..."
    elif eta_seconds is not None and eta_seconds > 0:
        eta_str = f"ETA {format_hms(eta_seconds)}"
    else:
        eta_str = "ETA --:--"

    pct = (scanned / total) if total else 0.0
    pct = max(0.0, min(1.0, pct))
    pct_str = f"{pct * 100:5.1f}%"

    use_ansi = _ansi_supported()
    use_unicode = _use_unicode()

    # Largura da barra: reserva espaco para " [bar] 100.0%  999.999/999.999"
    fixed_tail = f" {pct_str}  {_fmt_num(scanned)}/{_fmt_num(total)}"
    bar_width = max(8, min(34, cols - len(fixed_tail) - 3))
    filled = int(bar_width * pct)
    if use_unicode:
        bar_chars = ("█" * filled) + ("░" * (bar_width - filled))
    else:
        bar_chars = ("=" * filled) + ("-" * (bar_width - filled))

    if use_ansi:
        bar_colored = f"{Colors.CYAN}{bar_chars}{Colors.ENDC}"
        count_part = f"{Colors.BOLD}{_fmt_num(scanned)}/{_fmt_num(total)}{Colors.ENDC}"
        pct_part = f"{Colors.BOLD}{pct_str}{Colors.ENDC}"
        bar_line = f" [{bar_colored}] {pct_part}  {count_part}"
    else:
        bar_line = f" [{bar_chars}] {pct_str}  {_fmt_num(scanned)}/{_fmt_num(total)}"
    lines = [bar_line]

    # Linha de topicos + contadores + velocidade/ETA
    stats_plain = f"C:{cloned} I:{ignored} E:{errors}  {rate:.1f} msg/s  {eta_str}"
    header_plain = status if status else ""
    if use_ansi:
        title_part = f"{Colors.CYAN}{Colors.BOLD}{header_plain}{Colors.ENDC}" if header_plain else ""
        stats_part = (
            f"{Colors.GREEN}C:{cloned}{Colors.ENDC} "
            f"{Colors.WARNING}I:{ignored}{Colors.ENDC} "
            f"{Colors.FAIL}E:{errors}{Colors.ENDC}  "
            f"{Colors.BLUE}{rate:.1f} msg/s{Colors.ENDC}  "
            f"{Colors.BLUE}{eta_str}{Colors.ENDC}"
        )
    else:
        title_part = header_plain
        stats_part = stats_plain

    sep = "  •  " if use_unicode else "  |  "
    # Se nao cabe em uma linha, quebra em duas
    plain_len = len(header_plain) + (len(sep) if header_plain else 0) + len(stats_plain)
    if plain_len <= cols:
        line2 = f"{title_part}{sep if header_plain else ''}{stats_part}"
        lines.append(line2)
    else:
        if header_plain:
            max_title = max(10, cols - 1)
            short_title = header_plain
            if len(short_title) > max_title:
                short_title = short_title[:max_title - 1] + ("…" if use_unicode else "...")
            if use_ansi:
                lines.append(f"{Colors.CYAN}{Colors.BOLD}{short_title}{Colors.ENDC}")
            else:
                lines.append(short_title)
        lines.append((" " if use_ansi else "") + stats_part)

    # Linha extra de transferencia (download/upload)
    global _transfer, _transfer_until
    if _transfer is not None:
        if _transfer_until and time.time() > _transfer_until:
            _transfer = None
        else:
            tr = _transfer
            t_pct = (tr["current"] / tr["total"]) if tr["total"] else 0
            t_pct = max(0.0, min(1.0, t_pct))
            t_width = max(6, min(20, cols - 42))
            t_filled = int(t_width * t_pct)
            if use_unicode:
                t_bar = ("█" * t_filled) + ("░" * (t_width - t_filled))
            else:
                t_bar = ("=" * t_filled) + ("-" * (t_width - t_filled))
            cur_mb = tr["current"] / (1024 * 1024)
            tot_mb = tr["total"] / (1024 * 1024)
            tr_plain = (f"{tr['context']} [{tr['action']}] [{t_bar}] {t_pct * 100:.0f}% "
                        f"{cur_mb:.1f}/{tot_mb:.1f}MB @ {tr['speed']:.2f} Mbps")
            if len(tr_plain) > cols:
                tr_plain = tr_plain[:cols - 1] + "…"
            if use_ansi:
                lines.append(f" {Colors.HEADER}{tr_plain}{Colors.ENDC}")
            else:
                lines.append(f" {tr_plain}")
    return lines


def render_progress(scanned, total, cloned, ignored, errors, start_ts, status="", estimator=None):
    global _progress_state, _last_nontty_print
    if _ui_sink is not None:
        _ui_sink.set_progress(scanned, total, cloned, ignored, errors, start_ts, status, estimator)
        return
    _progress_state = {
        "scanned": scanned,
        "total": total,
        "cloned": cloned,
        "ignored": ignored,
        "errors": errors,
        "start_ts": start_ts,
        "status": status,
        "estimator": estimator,
    }

    if not sys.stdout.isatty():
        # Modo nao interativo: imprime linhas esparsas e legiveis
        now = time.time()
        done = total > 0 and scanned >= total
        if done or now - _last_nontty_print >= 5.0:
            _last_nontty_print = now
            lines = _build_lines(_progress_state)
            plain = " | ".join(
                __import__("re").sub(r"\x1b\[[0-9;]*m", "", ln).strip() for ln in lines
            )
            print(plain, flush=True)
        return

    _clear_block()
    _write_block(_build_lines(_progress_state))


def render_transfer(action_name, context, current, total, speed_mbps):
    global _transfer, _transfer_until
    if _ui_sink is not None:
        _ui_sink.set_transfer(action_name, context, current, total, speed_mbps)
        return
    if not sys.stdout.isatty():
        return
    now = time.time()
    _transfer = {
        "action": action_name,
        "context": context or "",
        "current": current,
        "total": total,
        "speed": speed_mbps,
    }
    _transfer_until = (now + 0.5) if (total and current >= total) else 0.0
    if _progress_state is not None:
        _redraw_state()


def end_progress():
    """Finaliza a barra atual deixando a ultima linha visivel e libera o estado."""
    global _drawn, _drawn_lines, _progress_state, _transfer, _transfer_until
    if _ui_sink is not None:
        _ui_sink.end_progress()
        return
    if sys.stdout.isatty() and _drawn:
        sys.stdout.write("\n")
        sys.stdout.flush()
    _drawn = False
    _drawn_lines = 0
    _progress_state = None
    _transfer = None
    _transfer_until = 0.0


def count_to_process(client, origin_chat, topic_id, last_id):
    try:
        if topic_id:
            return client.get_messages(origin_chat, reply_to=topic_id, limit=0).total
        else:
            return client.get_messages(origin_chat, limit=0).total
    except Exception as e:
        logging.error(f"Falha ao contar mensagens: {e}")
        return 0


def create_progress_callback(action_name, context=""):
    """
    Cria um callback de progresso para download/upload.
    """
    start_time = time.time()
    last_time = start_time
    last_bytes = 0
    prefix = f"[{context}]" if context else ""

    def callback(current, total):
        nonlocal last_time, last_bytes
        now = time.time()
        time_diff = now - last_time
        if time_diff < 0.2 and current < total:
            return
        bytes_diff = current - last_bytes
        speed = bytes_diff / time_diff if time_diff > 0 else 0
        speed_mbps = (speed * 8) / (1024 * 1024)
        render_transfer(action_name, context, current, total, speed_mbps)
        last_time = now
        last_bytes = current

    return callback
