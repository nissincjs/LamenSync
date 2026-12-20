import os
import sys
import time
import logging
import subprocess
import mimetypes
from telethon.errors.rpcerrorlist import FloodWaitError

from lamensync_core.config import TEMP_DIR
from lamensync_core.client_manager import safe_reconnect, ensure_connected


class PermanentMediaError(RuntimeError):
    """Erro permanente ao lidar com uma midia (nao adianta tentar de novo)."""

    def __init__(self, message_id, reason):
        self.message_id = message_id
        self.reason = reason
        super().__init__(f"msg {message_id}: {reason}")


PERMANENT_MEDIA_ERROR_MARKERS = (
    "provided media object is invalid",
    "media object is invalid",
    "cannot cast messagemediaunsupported",
    "cannot cast",  # ex.: Cannot cast MessageMediaUnsupported to InputFileLocation
    "messagemediaunsupported",
    "message_media_unsupported",
    "media_invalid",
    "media_empty",
    "such as games as users",
    "unsupported media",
    "to any kind of inputfilelocation",
    "caption is too long",
    "caption_too_long",
)

# Tipos de midia que nao possuem arquivo baixavel/reenviavel pelo fluxo normal.
UNSUPPORTED_MEDIA_TYPES = {
    "MessageMediaUnsupported",
    "MessageMediaEmpty",
    "MessageMediaGame",
    "MessageMediaStory",
    "MessageMediaPaidMedia",
    "MessageMediaGiveaway",
    "MessageMediaGiveawayResults",
    "MessageMediaPoll",
    "MessageMediaDice",
    "MessageMediaGeo",
    "MessageMediaGeoLive",
    "MessageMediaVenue",
    "MessageMediaContact",
    "MessageMediaInvoice",
    "MessageMediaToDo",
}


def is_permanent_media_error(error_str):
    text = (error_str or "").lower()
    return any(marker in text for marker in PERMANENT_MEDIA_ERROR_MARKERS)


def get_media_type_name(message):
    media = getattr(message, "media", None)
    return type(media).__name__ if media is not None else ""


def is_webpage_media(message):
    return get_media_type_name(message) == "MessageMediaWebPage"


def get_unsupported_media_reason(message):
    """Retorna o nome do tipo se a midia nao for clonavel pelo fluxo direto, senao None."""
    name = get_media_type_name(message)
    if name in UNSUPPORTED_MEDIA_TYPES:
        return name
    return None


def clean_temp_dir():
    """Limpa o diretório temporário de forma segura"""
    try:
        if os.path.exists(TEMP_DIR):
            for file in os.listdir(TEMP_DIR):
                try:
                    os.remove(os.path.join(TEMP_DIR, file))
                except Exception as e:
                    logging.error(f"Erro ao limpar {file}: {e}")
    except Exception as e:
        logging.error(f"Erro ao acessar diretório temporário: {e}")


def get_messages_safely(client, origin_chat, topic_id, last_id, limit):
    """Obtém mensagens de forma segura com tratamento de erros"""
    max_attempts = 3
    for attempt in range(1, max_attempts + 1):
        try:
            kwargs = dict(reverse=True, min_id=last_id, limit=limit)
            if topic_id:
                kwargs["reply_to"] = topic_id

            # Verificar conexão antes de obter mensagens
            if not client.is_connected():
                print("Conexão perdida! Tentando reconectar...")
                if not safe_reconnect(client):
                    print("Falha ao reconectar. Encerrando.")
                    return None

            batch = list(client.iter_messages(origin_chat, **kwargs))
            return batch
        except Exception as e:
            logging.error(f"Erro ao obter mensagens (tentativa {attempt}/{max_attempts}): {e}")
            if attempt < max_attempts:
                print(f"Tentando novamente... ({attempt}/{max_attempts})")
                time.sleep(2 ** attempt)  # Backoff exponencial
            else:
                print("Falha ao obter mensagens após várias tentativas.")
                return None

    return None


def send_with_retries(send_callable, max_tries=3):
    last_exc = None
    for attempt in range(1, max_tries + 1):
        try:
            return send_callable()
        except FloodWaitError as e:
            logging.error(f"FloodWait: aguardando {e.seconds}s (tentativa {attempt}/{max_tries})")
            time.sleep(e.seconds)
            last_exc = e
        except Exception as e:
            logging.error(f"Erro no envio (tentativa {attempt}/{max_tries}): {e}")
            time.sleep(1.0)
            last_exc = e
    if last_exc:
        raise last_exc


def generate_video_thumbnail(video_path, message_id):
    """
    Gera uma thumbnail JPEG a partir do vídeo baixado usando ffmpeg.
    
    Tenta múltiplas posições de seek (0s, 1s, 5s) para encontrar um
    keyframe válido. Se nenhum keyframe for encontrado, gera uma
    thumb preta de 320x180 como fallback garantido.
    
    Args:
        video_path: Caminho do arquivo de vídeo
        message_id: ID da mensagem (para nome do arquivo de thumb)
    
    Returns:
        Caminho do arquivo JPEG da thumbnail, ou None em caso de falha
    """
    thumb_path = os.path.join(TEMP_DIR, f"thumb_{message_id}.jpg")
    
    def _try_seek(seek_seconds):
        """Tenta extrair um frame em seek_seconds usando input seeking"""
        try:
            result = subprocess.run(
                [
                    "ffmpeg", "-y", "-loglevel", "error",
                    "-ss", str(seek_seconds),
                    "-i", video_path,
                    "-frames:v", "1",
                    "-q:v", "8",
                    "-vf", "scale=320:-1",
                    thumb_path,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=5,
            )
            if result.returncode == 0 and os.path.exists(thumb_path):
                if os.path.getsize(thumb_path) > 500:
                    return True
            return False
        except Exception:
            return False
    
    try:
        # Tenta múltiplas posições: 0s, 1s, 5s
        for pos in [0, 1, 5]:
            if _try_seek(pos):
                return thumb_path
        
        # Fallback: thumb preta de placeholder (sempre funciona)
        subprocess.run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-f", "lavfi",
                "-i", "color=c=black:s=320x180:d=0.1",
                "-frames:v", "1",
                thumb_path,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        if os.path.exists(thumb_path) and os.path.getsize(thumb_path) > 300:
            return thumb_path
        
        return None
    except Exception as e:
        logging.error(f"Erro ao gerar thumbnail com ffmpeg (msg {message_id}): {e}")
        return None


def extract_telegram_thumb(client, message_id, video_attr):
    """
    Tenta extrair a thumbnail nativa do Telegram do vídeo.
    
    Primeiro tenta os bytes diretos (PhotoStrippedSize),
    depois tenta baixar via download_media (PhotoSize).
    Se ambos falharem, retorna None para que o ffmpeg seja usado como fallback.
    
    Args:
        client: TelegramClient conectado
        message_id: ID da mensagem
        video_attr: Atributo message.video
    
    Returns:
        Caminho do arquivo JPEG da thumbnail, ou None
    """
    if not hasattr(video_attr, 'thumbs') or not video_attr.thumbs:
        return None
    
    thumb_path = os.path.join(TEMP_DIR, f"thumb_{message_id}_native.jpg")
    
    # Estratégia 1: PhotoSize com type='m' (médio, geralmente 320px)
    for t in video_attr.thumbs:
        if getattr(t, 'type', '') == 'm':
            try:
                result = client.download_media(t, file=thumb_path)
                if result and os.path.exists(result) and os.path.getsize(result) > 500:
                    return result
            except Exception:
                pass
    
    # Estratégia 2: bytes diretos (PhotoStrippedSize)
    for t in video_attr.thumbs:
        if hasattr(t, 'bytes') and t.bytes and len(t.bytes) > 500:
            try:
                with open(thumb_path, "wb") as f:
                    f.write(t.bytes)
                if os.path.getsize(thumb_path) > 500:
                    return thumb_path
            except Exception:
                pass
    
    # Estratégia 3: download_media em qualquer thumb com location
    for t in video_attr.thumbs:
        if hasattr(t, 'location') and t.location:
            try:
                result = client.download_media(t, file=thumb_path)
                if result and os.path.exists(result) and os.path.getsize(result) > 500:
                    return result
            except Exception:
                pass
    
    return None


MIME_EXT_MAP = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
    "video/x-matroska": ".mkv",
    "audio/ogg": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp3": ".mp3",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/flac": ".flac",
    "audio/x-wav": ".wav",
    "audio/wav": ".wav",
    "application/x-tgsticker": ".tgs",
    "application/x-tgsticker-v2": ".tgs",
    "application/pdf": ".pdf",
    "application/zip": ".zip",
    "application/x-rar-compressed": ".rar",
    "application/x-7z-compressed": ".7z",
    "application/gzip": ".gz",
    "text/plain": ".txt",
    "application/json": ".json",
}


def _unwrap_media_attr(media_attr):
    name = type(media_attr).__name__
    if name == "MessageMediaDocument":
        return getattr(media_attr, "document", None) or media_attr
    if name == "MessageMediaPhoto":
        return getattr(media_attr, "photo", None) or media_attr
    return media_attr


def derive_media_extension(media_attr, original_name=None):
    media = _unwrap_media_attr(media_attr)
    name = type(media).__name__
    if name in ("Photo", "PhotoEmpty"):
        return ".jpg"

    mime = (getattr(media, "mime_type", None) or getattr(media, "mime", None) or "").lower()
    ext = MIME_EXT_MAP.get(mime)
    if not ext and mime:
        guessed = mimetypes.guess_extension(mime)
        if guessed:
            ext = ".jpg" if guessed in (".jpe", ".jpeg") else guessed

    attrs = getattr(media, "attributes", None) or []
    attr_types = {type(a).__name__ for a in attrs}
    if not ext:
        if "DocumentAttributeSticker" in attr_types:
            if "tgsticker" in mime:
                ext = ".tgs"
            elif "webm" in mime:
                ext = ".webm"
            else:
                ext = ".webp"
        elif "DocumentAttributeVideo" in attr_types:
            ext = ".mp4"
        elif "DocumentAttributeAudio" in attr_types:
            voice = any(
                type(a).__name__ == "DocumentAttributeAudio" and getattr(a, "voice", False)
                for a in attrs
            )
            ext = ".ogg" if voice else ".mp3"
        elif "DocumentAttributeImageSize" in attr_types:
            ext = ".jpg"

    if not ext and original_name:
        original_ext = os.path.splitext(original_name)[1]
        if original_ext:
            ext = original_ext
    return ext or ""


def derive_media_filename(message_id, media_attr):
    media = _unwrap_media_attr(media_attr)
    original_name = getattr(media, "file_name", None)
    if not original_name:
        for attr in getattr(media, "attributes", None) or []:
            file_name = getattr(attr, "file_name", None)
            if file_name:
                original_name = file_name
                break

    ext = derive_media_extension(media_attr, original_name)
    if original_name:
        safe_name = os.path.basename(original_name)
        safe_name = "".join(c for c in safe_name if c.isalnum() or c in "._-() ")
        safe_name = safe_name.strip()
        if safe_name:
            base, current_ext = os.path.splitext(safe_name)
            if not current_ext and ext:
                safe_name = safe_name + ext
            return f"msg_{message_id}_{safe_name}"
    return f"msg_{message_id}{ext}"


def download_media_resumable(client, message_id, media_attr, progress_callback=None):
    """
    Download de mídia com suporte a resume automático usando iter_download.

    Preserva o nome original do arquivo (via media_attr.file_name ou
    derivado do mime_type) para que o Telegram reconheça o tipo correto
    (ex: vídeo com streaming, não documento genérico).

    Args:
        client: TelegramClient conectado
        message_id: ID da mensagem (usado no nome do arquivo para resume)
        media_attr: Atributo de mídia (message.video, message.photo, etc.)
        progress_callback: Callback de progresso

    Returns:
        Caminho do arquivo baixado, ou None em caso de falha.
        O arquivo parcial permanece no disco para retomada futura.
    """
    try:
        safe_name = derive_media_filename(message_id, media_attr)
        filepath = os.path.join(TEMP_DIR, safe_name)

        # Remove arquivo legado sem extensao (ex.: msg_171605) de versoes antigas
        legacy_path = os.path.join(TEMP_DIR, f"msg_{message_id}")
        if legacy_path != filepath and os.path.exists(legacy_path):
            try:
                os.remove(legacy_path)
            except Exception:
                pass

        offset = 0

        # Tenta obter o tamanho total do arquivo via media_attr.size
        expected_size = getattr(media_attr, "size", None)

        # Verifica se já existe arquivo parcial no disco
        if os.path.exists(filepath):
            offset = os.path.getsize(filepath)
            if offset > 0:
                try:
                    from lamensync_core.progress_renderer import log_above
                    log_above(f"  [RESUME] Continuando download de {safe_name} "
                              f"a partir de {offset / (1024*1024):.1f} MB")
                except Exception:
                    print(f"  [RESUME] Continuando download de {safe_name} "
                          f"a partir de {offset / (1024*1024):.1f} MB")

        # Usa iter_download com offset para retomar de onde parou
        with open(filepath, "ab") as fd:
            for chunk in client.iter_download(
                media_attr,
                offset=offset,
                request_size=512 * 1024,  # 512KB chunks
            ):
                fd.write(chunk)
                if progress_callback and expected_size:
                    progress_callback(min(fd.tell(), expected_size), expected_size)

        logging.info(f"Download resumível concluído: {filepath}")
        return filepath
    except PermanentMediaError:
        raise
    except Exception as e:
        # Arquivo parcial permanece em disco para resume futuro
        logging.error(f"Download resumível falhou (msg {message_id}): {e}")
        if is_permanent_media_error(str(e)):
            raise PermanentMediaError(message_id, str(e)) from e
        return None


def refetch_message(client, origin_chat, message_id, topic_id=None):
    """
    Re-fetch uma mensagem especifica do Telegram para obter referencias de
    arquivo frescas (file references nao expiradas).

    Returns:
        Objeto Message com referencia fresca, ou None em caso de falha.
    """
    try:
        kwargs = dict(ids=message_id)
        results = client.get_messages(origin_chat, **kwargs)
        if results and len(results) > 0:
            return results[0]
        return None
    except Exception as e:
        logging.error(f"Falha ao re-fetch mensagem {message_id}: {e}")
        return None


def send_media_robust(client, destination_entity, origin_chat, message,
                      caption, entities, should_download,
                      send_forward_fn, send_upload_fn, download_fn,
                      topic_id=None, max_attempts=5):
    """
    Envio robusto de midia com multiplos niveis de fallback progressivo.

    Estrategia por tentativa:
    1. Se should_download=True: download local + upload (pula forward)
    2. Tentativa 1 (normal): forward/enviar direto
    3. Se erro de "file reference expired": re-fetch da mensagem para obter
       referencia fresca + retry do forward
    4. Fallback universal: download local + upload (resolve protegido,
       referencia expirada, e a maioria dos outros erros)
    5. Com backoff exponencial entre tentativas: 2s, 4s, 8s, 16s, 32s

    Se TODAS as tentativas falharem (incluindo download+upload),
    levanta SystemExit(3) para que o supervisor reinicie o script.
    O estado salvo garante que a mensagem sera retentada no restart.

    Args:
        client: TelegramClient conectado
        destination_entity: Entidade do canal de destino
        origin_chat: ID do chat de origem
        message: Objeto Message completo do Telethon
        caption: Texto da legenda
        entities: Entidades de formatacao da legenda
        should_download: Se True, sempre baixa e faz upload (modo forçado)
        send_forward_fn: callable() que envia a midia por forward/referencia
        send_upload_fn: callable(filepath) que faz upload de arquivo local
        download_fn: callable() que baixa a midia e retorna filepath ou None
        topic_id: ID do topico (se aplicavel)
        max_attempts: Numero maximo de tentativas antes de desistir

    Returns:
        (sent: bool, errors_increment: int, destination_entity: object)
    """
    force_download = should_download
    last_error_str = ""

    for attempt in range(1, max_attempts + 1):
        try:
            if force_download:
                result = download_fn()
                if isinstance(result, tuple):
                    filepath, extra = result
                else:
                    filepath, extra = result, None

                if filepath:
                    if extra is not None:
                        send_upload_fn(filepath, extra)
                    else:
                        send_upload_fn(filepath)
                    return True, 0, destination_entity
                else:
                    raise RuntimeError(f"Download retornou None (msg {message.id})")
            else:
                send_forward_fn()
                return True, 0, destination_entity

        except PermanentMediaError:
            raise

        except FloodWaitError as e:
            logging.warning(f"FloodWait {e.seconds}s na tentativa {attempt}/{max_attempts}")
            time.sleep(e.seconds)
            last_error_str = str(e)
            # FloodWait nao eh erro permanente -- continua tentando
            continue

        except Exception as e:
            last_error_str = str(e).lower()
            logging.error(f"Falha ao enviar midia msg {message.id} "
                          f"(tentativa {attempt}/{max_attempts}): {e}")

            if is_permanent_media_error(last_error_str):
                logging.warning(f"Erro permanente de midia na msg {message.id}: {e}")
                raise PermanentMediaError(message.id, last_error_str) from e

            if "file reference" in last_error_str or "expired" in last_error_str:
                fresh_msg = refetch_message(client, origin_chat, message.id,
                                           topic_id)
                if fresh_msg:
                    message = fresh_msg
                    media_type = _guess_media_type(message)
                    if media_type:
                        setattr(message, media_type,
                                getattr(fresh_msg, media_type, None))
                    force_download = False
                    logging.info(f"Referencia de arquivo atualizada para "
                                 f"msg {message.id}, retrying forward...")
                    continue

            force_download = True

            if attempt < max_attempts:
                wait = min(2 ** attempt, 60)
                logging.info(f"Aguardando {wait}s antes da proxima tentativa "
                             f"para msg {message.id}...")
                time.sleep(wait)
                ok, new_entity = ensure_connected(client, destination_entity)
                if ok:
                    destination_entity = new_entity

            continue

    logging.critical(f"Todas as {max_attempts} tentativas falharam para "
                     f"msg {message.id}. Ultimo erro: {last_error_str}")
    raise SystemExit(3)


def _guess_media_type(message):
    """
    Detecta qual o tipo de midia principal da mensagem.

    Returns:
        String com o nome do atributo ('video', 'photo', 'audio',
        'document', 'sticker') ou None se nao houver midia conhecida.
    """
    for attr in ('video', 'photo', 'audio', 'document', 'sticker'):
        if getattr(message, attr, None):
            return attr
    return None