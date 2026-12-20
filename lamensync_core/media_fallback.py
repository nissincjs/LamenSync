import os
import re
import html
import logging
import urllib.request
import urllib.parse

from lamensync_core.config import TEMP_DIR

META_TAG_RE = re.compile(r"<meta\b[^>]*>", re.IGNORECASE)
ATTR_RE = re.compile(r"([a-zA-Z0-9:_-]+)\s*=\s*[\"']([^\"']*)[\"']")
VIDEO_SRC_RE = re.compile(r"<video\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36")

EXT_BY_CONTENT_TYPE = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "application/octet-stream": ".bin",
}


def _extract_media_urls(html_text):
    metas = {}
    for tag in META_TAG_RE.findall(html_text):
        attrs = {k.lower(): html.unescape(v) for k, v in ATTR_RE.findall(tag)}
        key = (attrs.get("property") or attrs.get("name") or "").lower()
        content = attrs.get("content")
        if key and content:
            metas[key] = content

    candidates = []
    for key in (
        "og:video:secure_url",
        "og:video:url",
        "og:video",
        "twitter:player:stream",
        "og:image:secure_url",
        "og:image",
        "twitter:image",
    ):
        url = metas.get(key)
        if url:
            candidates.append(url)

    for url in VIDEO_SRC_RE.findall(html_text):
        candidates.append(html.unescape(url))

    seen = set()
    unique = []
    for url in candidates:
        if not url.startswith(("http://", "https://")):
            continue
        if url in seen:
            continue
        seen.add(url)
        unique.append(url)
    return unique


def _fetch_text(url, timeout=15):
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(2 * 1024 * 1024)
        charset = resp.headers.get_content_charset() or "utf-8"
        return data.decode(charset, errors="replace")


def _download_file(url, message_id, timeout=30):
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Referer": "https://t.me/",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        content_type = (resp.headers.get_content_type() or "").lower()
        if content_type in ("text/html", "text/plain", "application/json"):
            raise ValueError(f"URL retornou {content_type}, não é mídia direta")
        path_ext = os.path.splitext(urllib.parse.urlparse(url).path)[1]
        ext = EXT_BY_CONTENT_TYPE.get(content_type) or path_ext or ".bin"
        filepath = os.path.join(TEMP_DIR, f"web_msg_{message_id}{ext}")
        os.makedirs(TEMP_DIR, exist_ok=True)
        with open(filepath, "wb") as fd:
            while True:
                chunk = resp.read(512 * 1024)
                if not chunk:
                    break
                fd.write(chunk)
        if os.path.getsize(filepath) == 0:
            os.remove(filepath)
            raise ValueError("Arquivo baixado está vazio")
        return filepath


def try_public_web_download(client, origin_chat, message_id):
    """Fallback para canais publicos: baixa midia pelo preview web do Telegram.

    Nao funciona para canais privados/invite-only nem para conteudo protegido.
    Retorna o caminho do arquivo baixado ou None.
    """
    if os.getenv("LAMENSYNC_PUBLIC_WEB_FALLBACK", "1") == "0":
        return None

    try:
        entity = client.get_entity(origin_chat)
    except Exception as e:
        logging.warning(f"Fallback web: não foi possível obter entidade do canal: {e}")
        return None

    username = getattr(entity, "username", None)
    if not username:
        logging.info("Fallback web indisponível: canal sem username público (privado).")
        return None

    page_url = f"https://t.me/{username}/{message_id}?embed=1&mode=tme"
    try:
        html_text = _fetch_text(page_url)
    except Exception as e:
        logging.warning(f"Fallback web: falha ao buscar {page_url}: {e}")
        return None

    urls = _extract_media_urls(html_text)
    for url in urls:
        try:
            filepath = _download_file(url, message_id)
            logging.info(f"Fallback web: mídia baixada de {url} -> {filepath}")
            try:
                from lamensync_core.progress_renderer import log_above
                log_above(f"  [FALLBACK WEB] Mídia da msg {message_id} baixada pelo preview público.")
            except Exception:
                print(f"  [FALLBACK WEB] Mídia da msg {message_id} baixada pelo preview público.")
            return filepath
        except Exception as e:
            logging.warning(f"Fallback web: URL {url} falhou: {e}")
            continue

    logging.info(f"Fallback web: nenhuma mídia direta encontrada para msg {message_id}")
    return None
