import sys
import time
import logging

from lamensync_core.time_estimator import format_hms
from lamensync_core.ui_helpers import get_term_cols

def render_progress(scanned, total, cloned, ignored, errors, start_ts, status="", estimator=None):
    cols = max(20, get_term_cols())
    now = time.time()
    elapsed = max(1e-6, now - start_ts)
    
    # Calcular taxa atual
    rate = scanned / elapsed
    
    # Calcular estimativa de tempo restante
    eta_seconds = None
    if estimator and scanned > 0 and total > scanned:
        # Usar o estimador avançado
        remaining = total - scanned
        eta_seconds = estimator.estimate_remaining(remaining)
    
    # Fallback para cálculo simples se o estimador não estiver disponível
    if eta_seconds is None and rate > 0 and total > scanned:
        eta_seconds = (total - scanned) / rate
    
    # Formatar ETA
    eta_str = "ETA --:--"
    if eta_seconds is not None and eta_seconds > 0:
        eta_str = f"ETA {format_hms(eta_seconds)}"
    
    pct = (scanned / total) if total else 0.0
    pct = max(0.0, min(1.0, pct))
    pct_str = f"{pct*100:5.1f}%"

    # Construir partes da barra de progresso
    parts_full = [
        "BAR",
        f"{scanned}/{total}",
        f"({pct_str})",
        f"C:{cloned}",
        f"I:{ignored}",
        f"E:{errors}",
        f"{rate:.1f}/s",
        eta_str,
    ]
    if status:
        parts_full.append(status)

    # Tentar diferentes níveis de compactação
    candidate_infos = [
        parts_full,
        [p for p in parts_full if "/s" not in p and "ETA" not in p],
        [p for p in parts_full if not p.startswith("E:") and "/s" not in p and "ETA" not in p],
        ["BAR", pct_str, f"C:{cloned}"],
        ["BAR", pct_str],
    ]

    line = ""
    for info_parts in candidate_infos:
        rest = " ".join([p for p in info_parts if p != "BAR"])
        max_bar = cols - len(rest) - 3
        max_bar = max(5, min(40, max_bar))
        filled = int(max_bar * pct)
        bar = "=" * filled + "-" * (max_bar - filled)
        line_try = f"[{bar}] {rest}"
        if len(line_try) <= cols:
            line = line_try
            break
    if not line:
        line = f"{pct_str}".rjust(min(cols, 6))

    sys.stdout.write("\r\033[K" + line)
    sys.stdout.flush()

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
    
    Args:
        action_name: Nome da ação ("Download", "Upload", etc.)
        context: Texto opcional de contexto (ex: "Msg 15/200")
    """
    start_time = time.time()
    last_time = start_time
    last_bytes = 0
    prefix = f"[{context}]" if context else ""
    
    def callback(current, total):
        nonlocal last_time, last_bytes
        now = time.time()
        time_diff = now - last_time
        
        # Evita divisão por zero e não atualiza rápido demais para poupar terminal
        if time_diff < 0.2 and current < total:
            return
            
        bytes_diff = current - last_bytes
        speed = bytes_diff / time_diff if time_diff > 0 else 0
        speed_mbps = (speed * 8) / (1024 * 1024)  # Mbps
        
        pct = (current / total * 100) if total else 0
        current_mb = current / (1024 * 1024)
        total_mb = total / (1024 * 1024)
        
        line = f"{prefix}[{action_name}] {current_mb:.1f}MB / {total_mb:.1f}MB ({pct:.1f}%) @ {speed_mbps:.2f} Mbps"
        sys.stdout.write(f"\r\033[K{line}")
        sys.stdout.flush()
        
        last_time = now
        last_bytes = current
        
    return callback

