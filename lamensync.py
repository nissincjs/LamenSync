import os
import sys
import subprocess

# Garante as dependências (autoinstalação universal: venv -> pip --user)
from lamensync_core.bootstrap import ensure_environment, maybe_install_ffmpeg, is_termux
ensure_environment()

import logging
import shutil
import time
import atexit
from datetime import datetime

import colorama
colorama.init(autoreset=True)

from telethon.sync import TelegramClient
from telethon.errors.rpcerrorlist import FloodWaitError, RPCError, AuthKeyDuplicatedError
from telethon.tl.types import MessageService

# Importações dos módulos refatorados
from lamensync_core.config import (
    TEMP_DIR, BATCH_SIZE, BATCH_DELAY, MESSAGE_DELAY_TEXT, MESSAGE_DELAY_MEDIA,
    RECONNECT_EVERY_N, PROGRESS_UPDATE_EVERY_MSGS, PROGRESS_UPDATE_EVERY_SECS,
    LOG_FILE, SESSION_NAME, get_api_credentials
)
from lamensync_core.ui_helpers import (
    Colors, color_print, print_header, print_cli_header, print_info,
    timed_input, ask_yes_no,
)

# Configuração de logging
logging.basicConfig(
    filename=LOG_FILE,
    level=logging.ERROR,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

from lamensync_core.time_estimator import TimeEstimator
from lamensync_core.client_manager import safe_reconnect, ensure_connected, delete_session_files, is_content_protected
from lamensync_core.menu_finder import get_menu_from_channel
from lamensync_core.state_manager import (
    save_resume_state, load_resume_state, delete_resume_state,
    display_resume_state, get_destination_option,
    make_topic_entry, normalize_state, configure_destinations
)
from lamensync_core.content_handler import get_chat_input, select_content_type, create_destination_channel
from lamensync_core.forum_destination import create_destination_topic
from lamensync_core.progress_renderer import (
    render_progress, count_to_process, create_progress_callback,
    log_above, end_progress, reset_progress,
)
from lamensync_core.cloner import (
    clean_temp_dir, get_messages_safely, send_with_retries,
    download_media_resumable, extract_telegram_thumb, generate_video_thumbnail,
    send_media_robust, PermanentMediaError, get_unsupported_media_reason,
    is_webpage_media,
)
from lamensync_core.media_fallback import try_public_web_download
from lamensync_core.text_utils import (
    utf16_len, split_text_entities, split_media_caption,
    MEDIA_CAPTION_LIMIT, TEXT_LIMIT,
)
from lamensync_core.updater import get_update_info, auto_update, restart_script, get_current_version


def _clean_terminal():
    """Limpa a linha atual do terminal - chamado no exit e Ctrl+C"""
    sys.stdout.write("\r\033[K")
    sys.stdout.flush()


def _shutdown_gracefully():
    """Safety net: limpa o terminal em qualquer saida abrupta"""
    _clean_terminal()
    print("\nEncerrado.")


_shutdown_registered = False


def _register_shutdown():
    global _shutdown_registered
    if not _shutdown_registered:
        atexit.register(_shutdown_gracefully)
        _shutdown_registered = True


def _ensure_topic_destination(client, origin_chat, topic_entry, interactive=True):
    """Garante que o topico tenha um canal de destino. Cria sob demanda se preciso."""
    tid = topic_entry.get('id')
    label = topic_entry.get('title') or ("Conversa inteira" if tid is None else f"Tópico {tid}")

    if topic_entry.get('destination_chat'):
        return topic_entry['destination_chat']

    log_above(f"Criando canal de destino para: {label}...")
    destination = create_destination_channel(client, origin_chat, tid, fail_soft=True)
    if not destination:
        if interactive:
            resp = ask_yes_no(
                f"Não foi possível criar o canal para '{label}'. "
                "Pular este tópico e continuar?", default="s"
            )
            if resp == 's':
                topic_entry['skipped'] = True
                topic_entry['done'] = True
                return None
            raise SystemExit(1)
        log_above(f"[AVISO] Falha ao criar canal para '{label}'. Pulando tópico.",
                  color=Colors.WARNING)
        topic_entry['skipped'] = True
        topic_entry['done'] = True
        return None

    dest_id, name, desc = destination
    topic_entry['destination_chat'] = dest_id
    topic_entry['channel_name'] = name
    topic_entry['channel_description'] = desc
    return dest_id


def _ensure_destination_topic(client, dest_chat, topic_entry, interactive=True):
    """Garante que o topico exista dentro do supergrupo de destino (modo forum)."""
    source_tid = topic_entry.get('id')
    if source_tid is None or source_tid == 1:
        # Topico Geral ja existe em todo forum; envio sem reply_to cai nele.
        return True
    if topic_entry.get('destination_topic_id') is not None:
        return True

    title = topic_entry.get('title') or f"Tópico {source_tid}"
    log_above(f"Criando tópico '{title}' no supergrupo de destino...")
    dest_topic_id = create_destination_topic(
        client, dest_chat, title,
        closed=bool(topic_entry.get('closed', False)),
        fail_soft=True,
    )
    if not dest_topic_id:
        if interactive:
            resp = ask_yes_no(
                f"Não foi possível criar o tópico '{title}'. "
                "Pular este tópico e continuar?", default="s"
            )
            if resp == 's':
                topic_entry['skipped'] = True
                topic_entry['done'] = True
                return False
            raise SystemExit(1)
        log_above(f"[AVISO] Falha ao criar o tópico '{title}'. Pulando tópico.",
                  color=Colors.WARNING)
        topic_entry['skipped'] = True
        topic_entry['done'] = True
        return False

    topic_entry['destination_topic_id'] = dest_topic_id
    return True


def _send_text_chunks(client, destination_entity, chunks, destination_topic_id):
    """Envia blocos de texto em ordem, preservando entidades e o tópico de destino."""
    for chunk_text, chunk_entities in chunks:
        if not chunk_text:
            continue
        kwargs = {}
        if chunk_entities:
            kwargs["formatting_entities"] = chunk_entities
        if destination_topic_id is not None:
            kwargs["reply_to"] = destination_topic_id
        send_with_retries(
            lambda t=chunk_text, k=kwargs: client.send_message(destination_entity, t, **k)
        )


def _send_via_public_fallback(client, origin_chat, message_id, destination_entity,
                              caption, entities, destination_topic_id):
    """Tenta baixar a mídia pelo preview web público do Telegram e enviá-la."""
    filepath = try_public_web_download(client, origin_chat, message_id)
    if not filepath:
        return False
    kwargs = dict(caption=caption or "")
    if entities:
        kwargs["formatting_entities"] = entities
    if destination_topic_id is not None:
        kwargs["reply_to"] = destination_topic_id
    try:
        send_with_retries(lambda: client.send_file(destination_entity, filepath, **kwargs))
        return True
    except Exception as e:
        logging.error(f"Falha ao enviar mídia obtida pelo fallback web (msg {message_id}): {e}")
        return False


def _get_destination_entity(client, destination_chat):
    for _ in range(5):
        try:
            return client.get_input_entity(destination_chat)
        except Exception as e:
            logging.error(f"Erro ao obter entidade de destino: {e}")
            time.sleep(5)
    return None


def _clone_topic(client, origin_chat, destination_chat, destination_entity,
                 topic_entry, content_types, should_download,
                 state, topic_index, status_text):
    """Clona todas as mensagens pendentes de um topico no seu canal de destino."""
    topic_id = topic_entry.get('id')
    last_id = topic_entry.get('last_id', 0)
    scanned = topic_entry.get('scanned', 0)
    cloned = topic_entry.get('cloned', 0)
    ignored = topic_entry.get('ignored', 0)
    errors = topic_entry.get('errors', 0)
    destination_topic_id = topic_entry.get('destination_topic_id')

    menu, menu_id = get_menu_from_channel(client, origin_chat, topic_id)

    total_to_scan = 0
    for _ in range(3):
        try:
            total_to_scan = count_to_process(client, origin_chat, topic_id, last_id)
            break
        except Exception as e:
            logging.error(f"Erro ao contar mensagens: {e}")
            time.sleep(5)
    log_above(f"Mensagens a processar: {total_to_scan}")

    processed_since_reconnect = 0
    start_ts = time.time()
    last_render = 0.0
    estimator = TimeEstimator()

    render_progress(scanned, total_to_scan, cloned, ignored, errors,
                    start_ts, status_text, estimator)

    batch_fail_count = 0
    while True:
        batch = get_messages_safely(client, origin_chat, topic_id, last_id, BATCH_SIZE)
        if batch is None:
            batch_fail_count += 1
            wait = min(batch_fail_count * 10, 120)
            logging.warning(f"Falha ao obter mensagens (tentativa {batch_fail_count}). Aguardando {wait}s...")
            log_above(f"[RETRY] Falha ao obter mensagens. Tentando novamente em {wait}s...",
                      color=Colors.WARNING)
            time.sleep(wait)
            ok, new_entity = ensure_connected(client, destination_chat)
            if ok:
                destination_entity = new_entity
                batch_fail_count = 0
            continue
        if not batch:
            # Fim das mensagens do tópico
            break
        batch_fail_count = 0

        if scanned > 0 and should_download:
            time.sleep(BATCH_DELAY)

        batch.sort(key=lambda m: m.id)

        for message in batch:
            try:
                will_clone = not isinstance(message, MessageService)
                message_start_time = time.time()
                message_type = "unknown"
                caption = ""
                entities = None

                if will_clone:
                    scanned += 1
                    msg_ctx = f"Msg {scanned}/{total_to_scan}"
                    _cb = lambda action: create_progress_callback(action, msg_ctx)
                    if getattr(message, "caption", None):
                        caption = message.caption or ""
                        entities = message.caption_entities or []
                    elif getattr(message, "message", None):
                        caption = message.message or ""
                        entities = message.entities or []
                    elif getattr(message, "text", None):
                        caption = message.text or ""
                        entities = message.entities or []

                    unsupported_reason = get_unsupported_media_reason(message)
                    webpage_media = is_webpage_media(message)
                    skip_media = bool(unsupported_reason) or webpage_media

                    caption_state = {'text': caption, 'entities': entities}
                    extra_text_chunks = []
                    caption_safe_limit = max(100, MEDIA_CAPTION_LIMIT - 24)
                    has_media_to_send = (
                        not webpage_media and
                        (any(getattr(message, a, None) for a in
                             ("photo", "video", "audio", "document", "sticker"))
                         or bool(getattr(message, "media", None)))
                    )
                    if (has_media_to_send and caption
                            and utf16_len(caption) > caption_safe_limit):
                        head_text, head_entities, followups = split_media_caption(
                            caption, entities or [], caption_safe_limit, TEXT_LIMIT
                        )
                        caption_state['text'] = head_text
                        caption_state['entities'] = head_entities
                        extra_text_chunks = followups
                        logging.warning(
                            f"Legenda da msg {message.id} excede {caption_safe_limit} "
                            f"unidades; enviando primeira parte na mídia e restante em "
                            f"{len(extra_text_chunks)} bloco(s)."
                        )

                    sent = False
                    media_attempted = None
                    if unsupported_reason:
                        logging.warning(f"Mídia não suportada ({unsupported_reason}) na msg {message.id}; "
                                        f"tentando fallback público.")
                        log_above(f"[AVISO] Mídia não suportada ({unsupported_reason}) na msg {message.id}; "
                                  f"tentando fallback web...", color=Colors.WARNING)
                        if _send_via_public_fallback(
                            client, origin_chat, message.id, destination_entity,
                            caption_state['text'], caption_state['entities'],
                            destination_topic_id
                        ):
                            sent = True
                            message_type = "web_fallback"
                            logging.info(f"Msg {message.id} clonada via fallback web público.")

                    def _make_forward_fn(media_attr, **extra_kwargs):
                        def fn():
                            kwargs = dict(caption=caption_state['text'], supports_streaming=extra_kwargs.get('supports_streaming', False), progress_callback=_cb("Sending"))
                            cur_entities = caption_state['entities']
                            if cur_entities:
                                kwargs["formatting_entities"] = cur_entities
                            if extra_kwargs.get("thumb"):
                                kwargs["thumb"] = extra_kwargs["thumb"]
                            if extra_kwargs.get("attributes"):
                                kwargs["attributes"] = extra_kwargs["attributes"]
                            if destination_topic_id is not None:
                                kwargs["reply_to"] = destination_topic_id
                            return client.send_file(destination_entity, media_attr, **kwargs)
                        return fn

                    def _make_upload_fn(**extra_kwargs):
                        def fn(filepath, extra=None):
                            kwargs = dict(caption=caption_state['text'], supports_streaming=extra_kwargs.get('supports_streaming', False), progress_callback=_cb("Upload"))
                            cur_entities = caption_state['entities']
                            if cur_entities:
                                kwargs["formatting_entities"] = cur_entities
                            if extra is not None:
                                kwargs["thumb"] = extra
                            elif extra_kwargs.get("thumb"):
                                kwargs["thumb"] = extra_kwargs["thumb"]
                            if extra_kwargs.get("attributes"):
                                kwargs["attributes"] = extra_kwargs["attributes"]
                            if extra_kwargs.get("mime_type"):
                                kwargs["mime_type"] = extra_kwargs["mime_type"]
                            if extra_kwargs.get("force_document") is not None:
                                kwargs["force_document"] = extra_kwargs["force_document"]
                            if extra_kwargs.get("voice_note"):
                                kwargs["voice_note"] = True
                            if extra_kwargs.get("video_note"):
                                kwargs["video_note"] = True
                            if destination_topic_id is not None:
                                kwargs["reply_to"] = destination_topic_id
                            return client.send_file(destination_entity, filepath, **kwargs)
                        return fn

                    def _make_download_fn(media_attr):
                        def fn():
                            return download_media_resumable(client, message.id, media_attr, progress_callback=_cb("Download"))
                        return fn

                    def _robust_send(forward_fn, upload_fn, download_fn):
                        try:
                            return send_media_robust(
                                client, destination_entity, origin_chat, message,
                                caption_state['text'], caption_state['entities'],
                                should_download,
                                forward_fn, upload_fn, download_fn, topic_id
                            )
                        except PermanentMediaError as e:
                            if "caption" in (e.reason or "") and caption_state['text']:
                                logging.warning(
                                    f"Telegram rejeitou a legenda da msg {message.id}; "
                                    f"reenviando mídia sem legenda e texto abaixo."
                                )
                                log_above(f"[AVISO] Legenda rejeitada na msg {message.id}; "
                                          f"reenviando mídia sem legenda e o texto abaixo.",
                                          color=Colors.WARNING)
                                head_text = caption_state['text']
                                head_entities = caption_state['entities'] or []
                                caption_state['text'] = ""
                                caption_state['entities'] = []
                                extra_text_chunks.insert(0, (head_text, head_entities))
                                return send_media_robust(
                                    client, destination_entity, origin_chat, message,
                                    "", [], should_download,
                                    forward_fn, upload_fn, download_fn, topic_id
                                )
                            raise

                    # FOTO
                    if not sent and not skip_media and "photo" in content_types and getattr(message, "photo", None):
                        message_type = "photo"
                        media_attempted = True
                        sent, err, destination_entity = _robust_send(
                            _make_forward_fn(message.photo),
                            _make_upload_fn(mime_type="image/jpeg", force_document=False),
                            _make_download_fn(message.photo)
                        )
                        errors += err

                    # VÍDEO
                    if not sent and not skip_media and "video" in content_types and getattr(message, "video", None):
                        message_type = "video"
                        media_attempted = True
                        doc_attrs = getattr(message.video, 'attributes', None)
                        video_mime = getattr(message.video, 'mime_type', None) or "video/mp4"

                        def _download_and_prep_video():
                            p = download_media_resumable(client, message.id, message.video, progress_callback=_cb("Download"))
                            if not p:
                                return None
                            nonlocal_video_thumb = extract_telegram_thumb(client, message.id, message.video)
                            if not nonlocal_video_thumb:
                                nonlocal_video_thumb = generate_video_thumbnail(p, message.id)
                            return p, nonlocal_video_thumb

                        sent, err, destination_entity = _robust_send(
                            _make_forward_fn(message.video, supports_streaming=True, attributes=doc_attrs),
                            _make_upload_fn(supports_streaming=True, attributes=doc_attrs, mime_type=video_mime),
                            _download_and_prep_video
                        )
                        errors += err

                    # ÁUDIO
                    if not sent and not skip_media and "audio" in content_types and getattr(message, "audio", None):
                        message_type = "audio"
                        media_attempted = True
                        audio_attrs = getattr(message.audio, 'attributes', None)
                        audio_mime = getattr(message.audio, 'mime_type', None)
                        is_voice = any(
                            type(a).__name__ == "DocumentAttributeAudio" and getattr(a, "voice", False)
                            for a in (audio_attrs or [])
                        )
                        upload_audio_kwargs = {}
                        if audio_attrs:
                            upload_audio_kwargs['attributes'] = audio_attrs
                        if audio_mime:
                            upload_audio_kwargs['mime_type'] = audio_mime
                        if is_voice:
                            upload_audio_kwargs['voice_note'] = True
                        sent, err, destination_entity = _robust_send(
                            _make_forward_fn(message.audio),
                            _make_upload_fn(**upload_audio_kwargs),
                            _make_download_fn(message.audio)
                        )
                        errors += err

                    # DOCUMENTO
                    if not sent and not skip_media and "document" in content_types and getattr(message, "document", None):
                        message_type = "document"
                        media_attempted = True
                        document_attrs = getattr(message.document, 'attributes', None)
                        document_mime = getattr(message.document, 'mime_type', None)
                        upload_doc_kwargs = {'force_document': True}
                        if document_attrs:
                            upload_doc_kwargs['attributes'] = document_attrs
                        if document_mime:
                            upload_doc_kwargs['mime_type'] = document_mime
                        sent, err, destination_entity = _robust_send(
                            _make_forward_fn(message.document),
                            _make_upload_fn(**upload_doc_kwargs),
                            _make_download_fn(message.document)
                        )
                        errors += err

                    # STICKER
                    if not sent and not skip_media and "sticker" in content_types and getattr(message, "sticker", None):
                        message_type = "sticker"
                        media_attempted = True

                        def _sticker_forward():
                            kwargs = dict(progress_callback=_cb("Sending"))
                            if destination_topic_id is not None:
                                kwargs["reply_to"] = destination_topic_id
                            return client.send_file(destination_entity, message.sticker, **kwargs)

                        def _sticker_upload(filepath):
                            kwargs = dict(progress_callback=_cb("Upload"))
                            sticker_attrs = getattr(message.sticker, "attributes", None)
                            sticker_mime = getattr(message.sticker, "mime_type", None)
                            if sticker_attrs:
                                kwargs["attributes"] = sticker_attrs
                            if sticker_mime:
                                kwargs["mime_type"] = sticker_mime
                            if destination_topic_id is not None:
                                kwargs["reply_to"] = destination_topic_id
                            return client.send_file(destination_entity, filepath, **kwargs)
                        sent, err, destination_entity = send_media_robust(
                            client, destination_entity, origin_chat, message,
                            "", [], should_download,
                            _sticker_forward,
                            _sticker_upload,
                            _make_download_fn(message.sticker),
                            topic_id
                        )
                        errors += err

                    # FALLBACK mídia genérica (apenas se nao identificamos tipo especifico)
                    if not sent and not skip_media and not media_attempted and getattr(message, "media", None):
                        message_type = "media"
                        media_attempted = True
                        media_obj = message.media
                        media_type_name = type(media_obj).__name__
                        if media_type_name == "MessageMediaDocument":
                            inner = getattr(media_obj, "document", None) or media_obj
                        elif media_type_name == "MessageMediaPhoto":
                            inner = getattr(media_obj, "photo", None) or media_obj
                        else:
                            inner = media_obj
                        inner_name = type(inner).__name__
                        fb_upload_kwargs = {}
                        if inner_name in ("Photo", "PhotoEmpty", "MessageMediaPhoto"):
                            fb_upload_kwargs = {'mime_type': "image/jpeg", 'force_document': False}
                        else:
                            inner_attrs = getattr(inner, "attributes", None)
                            inner_mime = getattr(inner, "mime_type", None)
                            is_sticker_doc = any(
                                type(a).__name__ == "DocumentAttributeSticker"
                                for a in (inner_attrs or [])
                            )
                            if inner_attrs:
                                fb_upload_kwargs['attributes'] = inner_attrs
                            if inner_mime:
                                fb_upload_kwargs['mime_type'] = inner_mime
                            if not is_sticker_doc:
                                fb_upload_kwargs['force_document'] = True
                        sent, err, destination_entity = _robust_send(
                            _make_forward_fn(media_obj),
                            _make_upload_fn(**fb_upload_kwargs),
                            _make_download_fn(inner)
                        )
                        errors += err

                    # TEXTO (apenas mensagens puramente de texto, sem midia)
                    if not sent and "text" in content_types and caption and not media_attempted:
                        message_type = "text"
                        text_chunks = split_text_entities(
                            caption, entities or [], TEXT_LIMIT
                        )
                        try:
                            _send_text_chunks(
                                client, destination_entity, text_chunks,
                                destination_topic_id
                            )
                            sent = True
                        except Exception as e:
                            errors += 1
                            logging.error(f"Erro enviando texto {message.id}: {e}")

                    if sent:
                        if extra_text_chunks and message_type != "text":
                            try:
                                _send_text_chunks(
                                    client, destination_entity, extra_text_chunks,
                                    destination_topic_id
                                )
                            except Exception as e:
                                errors += 1
                                logging.error(
                                    f"Erro enviando texto complementar da msg {message.id}: {e}"
                                )
                        cloned += 1
                        clean_temp_dir()
                    else:
                        if media_attempted:
                            errors += 1
                            logging.error(f"Falha total ao enviar midia da msg {message.id} "
                                          f"(tipo: {message_type}). Estado salvo. "
                                          f"O supervisor vai reiniciar.")
                            raise SystemExit(3)
                        else:
                            ignored += 1

                    msg_delay = MESSAGE_DELAY_TEXT if message_type == "text" else MESSAGE_DELAY_MEDIA
                    time.sleep(msg_delay)
                else:
                    ignored += 1

                last_id = message.id
                processed_since_reconnect += 1

                if menu_id and message.id == menu_id:
                    topic_entry['menu_found'] = True

                message_processing_time = time.time() - message_start_time
                estimator.add_message(message_type, message_processing_time)

                # Salvar estado após CADA mensagem processada
                topic_entry.update({
                    'last_id': last_id,
                    'scanned': scanned,
                    'cloned': cloned,
                    'ignored': ignored,
                    'errors': errors,
                })
                state['current_topic_index'] = topic_index
                state['last_run'] = datetime.now().isoformat()
                save_resume_state(state)

                if processed_since_reconnect >= RECONNECT_EVERY_N:
                    if not safe_reconnect(client):
                        log_above("Falha ao reconectar.", color=Colors.FAIL)
                        break
                    destination_entity = client.get_input_entity(destination_chat)
                    processed_since_reconnect = 0

                now = time.time()
                if (scanned % PROGRESS_UPDATE_EVERY_MSGS == 0) or (now - last_render >= PROGRESS_UPDATE_EVERY_SECS):
                    render_progress(scanned, total_to_scan, cloned, ignored, errors,
                                    start_ts, status_text, estimator=estimator)
                    last_render = now

            except FloodWaitError as e:
                errors += 1
                logging.error(f"FloodWait {e.seconds}s")
                for remaining in range(e.seconds, 0, -1):
                    time.sleep(1)
                    if remaining % 30 == 0:
                        sys.stdout.write(f"\r\033[KAguardando {remaining}s...")
                        sys.stdout.flush()
                sys.stdout.write("\r\033[K")
            except PermanentMediaError as e:
                logging.warning(f"Mídia com erro permanente na msg {getattr(message, 'id', None)} "
                                f"({e.reason}); tentando fallback web antes de ignorar.")
                log_above(f"[AVISO] Mídia inválida na msg {getattr(message, 'id', None)}; "
                          f"tentando fallback web...", color=Colors.WARNING)
                fallback_ok = False
                if will_clone:
                    if 'caption_state' in locals():
                        fb_caption = caption_state.get('text', '')
                        fb_entities = caption_state.get('entities') or []
                    else:
                        fb_caption = ""
                        fb_entities = []
                    fb_extra_chunks = extra_text_chunks
                    if "caption" in (e.reason or ""):
                        fb_caption = ""
                        fb_entities = []
                        if not fb_extra_chunks and caption:
                            fb_extra_chunks = split_text_entities(
                                caption, entities or [], TEXT_LIMIT
                            )
                    fallback_ok = _send_via_public_fallback(
                        client, origin_chat, getattr(message, 'id', 0),
                        destination_entity, fb_caption, fb_entities,
                        destination_topic_id
                    )
                    if fallback_ok:
                        if fb_extra_chunks and message_type != "text":
                            try:
                                _send_text_chunks(
                                    client, destination_entity, fb_extra_chunks,
                                    destination_topic_id
                                )
                            except Exception as ex:
                                errors += 1
                                logging.error(
                                    f"Erro enviando texto complementar da msg "
                                    f"{getattr(message, 'id', None)}: {ex}"
                                )
                        cloned += 1
                        clean_temp_dir()
                        logging.info(f"Msg {getattr(message, 'id', None)} clonada via fallback web.")
                    else:
                        ignored += 1
                        logging.warning(f"Msg {getattr(message, 'id', None)} ignorada: mídia permanente inválida.")
                last_id = getattr(message, 'id', last_id)
                processed_since_reconnect += 1
                estimator.add_message(message_type, time.time() - message_start_time)
                topic_entry.update({
                    'last_id': last_id,
                    'scanned': scanned,
                    'cloned': cloned,
                    'ignored': ignored,
                    'errors': errors,
                })
                state['current_topic_index'] = topic_index
                state['last_run'] = datetime.now().isoformat()
                save_resume_state(state)
                render_progress(scanned, total_to_scan, cloned, ignored, errors,
                                start_ts, status_text, estimator=estimator)
                last_render = time.time()

            except Exception as e:
                errors += 1
                logging.error(f"Erro ao processar mensagem {getattr(message, 'id', None)}: {e}")
                if getattr(message, 'id', None) is not None:
                    last_id = message.id
                    processed_since_reconnect += 1
                    topic_entry.update({
                        'last_id': last_id,
                        'scanned': scanned,
                        'cloned': cloned,
                        'ignored': ignored,
                        'errors': errors,
                    })
                    state['current_topic_index'] = topic_index
                    state['last_run'] = datetime.now().isoformat()
                    save_resume_state(state)

    render_progress(scanned, total_to_scan, cloned, ignored, errors,
                    start_ts, status_text, estimator=estimator)
    end_progress()

    if menu and not topic_entry.get('menu_found'):
        try:
            if destination_topic_id is not None:
                client.send_message(destination_entity, menu, reply_to=destination_topic_id)
            else:
                client.send_message(destination_entity, menu)
            log_above("Menu adicionado ao final do canal clonado.")
        except Exception as e:
            logging.error(f"Erro ao enviar menu: {e}")

    topic_entry.update({
        'last_id': last_id,
        'scanned': scanned,
        'cloned': cloned,
        'ignored': ignored,
        'errors': errors,
    })
    return destination_entity


def main(cli_options=None):
    _register_shutdown()
    opts = cli_options or {}
    interactive_cli = bool(cli_options)
    reset_progress()

    auto_resume_env = os.getenv("LAMENSYNC_AUTO_RESUME", "0") == "1"
    assume_yes = bool(opts.get("yes"))
    compact_label = opts.get("label") or opts.get("command") or ""

    if interactive_cli:
        print_cli_header(compact_label)
    else:
        print_header()

    # --- Verificação de ffmpeg ---
    if not shutil.which("ffmpeg"):
        can_prompt = sys.stdin.isatty() and not auto_resume_env
        maybe_install_ffmpeg(assume_yes=assume_yes and can_prompt)
        if not shutil.which("ffmpeg"):
            color_print("[AVISO]", Colors.WARNING)
            print("ffmpeg não encontrado no sistema.")
            print("  Miniaturas de vídeo não serão geradas (os vídeos ainda serão enviados).")
            if is_termux():
                print("  Instale com: pkg install ffmpeg\n")
            else:
                print("  Instale com: sudo apt install ffmpeg\n")

    # --- Verificação de atualizações ---
    if not opts.get("no_update"):
        print("Verificando atualizações...")
        if auto_resume_env or not sys.stdin.isatty():
            print("Verificação interativa de atualização ignorada (modo automático).\n")
        else:
            info = get_update_info()
            if info is None:
                print("Não foi possível verificar atualizações. Continuando com a versão atual.\n")
            elif info.get("available"):
                print("Nova versão disponível no GitHub!")
                local_line = f"  Versão atual: {info.get('local_version') or get_current_version()}"
                if info.get("local_commit"):
                    local_line += f" ({info['local_commit']})"
                print(local_line)
                remote_line = f"  Nova versão:  {info.get('remote_version') or 'disponível'}"
                if info.get("remote_commit"):
                    remote_line += f" ({info['remote_commit']})"
                print(remote_line)
                if info.get("summary"):
                    print(f"  Novidade: {info['summary']}")

                if assume_yes:
                    answer = "s"
                    print("Atualizando automaticamente (--yes)...")
                else:
                    answer = ask_yes_no("Deseja atualizar agora?", default="s")
                if answer == "s":
                    print("Atualizando...")
                    if auto_update():
                        restart_script()
                        return
                    else:
                        print("Não foi possível atualizar automaticamente.")
                        print("Execute 'git pull' manualmente ou continue com a versão atual.\n")
                else:
                    print("Continuando com a versão atual.\n")
            else:
                print("Você está na versão mais recente.\n")
    else:
        print("Verificação de atualização ignorada (--no-update).\n")

    if not interactive_cli:
        print_info()
    else:
        print("Use apenas em canais dos quais você é proprietário ou tem autorização.\n")

    api_id, api_hash = get_api_credentials()
    session_name = SESSION_NAME

    max_session_attempts = 3
    session_attempt = 0

    while session_attempt < max_session_attempts:
        session_attempt += 1
        client = TelegramClient(session_name, api_id, api_hash)

        try:
            print("Conectando...")
            client.start()

            if not client.is_connected():
                print("Falha de conexão com o Telegram.")
                raise SystemExit(1)

            break

        except KeyboardInterrupt:
            _clean_terminal()
            print("\nInterrompido.")
            raise SystemExit(0)
        except AuthKeyDuplicatedError:
            color_print("\n[ ERRO ]", Colors.FAIL)
            print("A sessão está sendo usada em múltiplos endereços IP simultaneamente.")
            print("Isso pode acontecer se você está executando o script em vários dispositivos ou redes.")

            if session_attempt < max_session_attempts:
                print(f"Tentativa {session_attempt}/{max_session_attempts}: Criando uma nova sessão...")
                deleted = delete_session_files(session_name)
                if deleted:
                    print(f"Arquivos de sessão excluídos: {', '.join(deleted)}")
                time.sleep(2)
            else:
                print("\nNúmero máximo de tentativas atingido. Não foi possível estabelecer uma sessão válida.")
                print("Tente novamente mais tarde ou verifique se o script não está rodando em outro lugar.")
                raise SystemExit(1)

        except Exception as e:
            print(f"Erro ao conectar: {e}")
            logging.error(f"Erro ao conectar: {e}")
            raise SystemExit(1)

    try:
        auto_resume = auto_resume_env
        saved_state = load_resume_state()
        resume_only = bool(opts.get("resume_only"))

        if resume_only and not saved_state:
            print("Nenhum estado salvo para retomar.")
            return

        resuming = False
        if saved_state:
            display_resume_state(saved_state)
            if auto_resume:
                print("[SUPERVISOR] Retomando automaticamente...")
                resuming = True
            elif resume_only or assume_yes:
                print("\nRetomando clonagem de onde parou...")
                resuming = True
            else:
                print("Deseja retomar a clonagem de onde parou?")
                print("1 - Sim, retomar")
                print("2 - Não, começar nova clonagem")
                choice = timed_input("Escolha uma opção (1-2) [1]: ", timeout=120, default="1")
                resuming = (choice == "1")
                if resuming:
                    print("\nRetomando clonagem de onde parou...")

        if resuming:
            state = normalize_state(saved_state)
            origin_chat = state['origin_chat']
            content_types = state.get(
                'content_types',
                ["text", "photo", "video", "audio", "document", "sticker"]
            )
            content_protected = is_content_protected(client, origin_chat)
        else:
            if saved_state:
                delete_resume_state()

            origin_chat, selected_topics = get_chat_input(
                client,
                preset_origin=opts.get("origin"),
                preset_topics=opts.get("topics"),
                assume_yes=assume_yes,
            )
            if selected_topics:
                topics_state = [make_topic_entry(t) for t in selected_topics]
            else:
                topics_state = [make_topic_entry({"id": None, "title": None})]

            destination_mode = configure_destinations(
                client, origin_chat, topics_state,
                preset_destination=opts.get("destination"),
                preset_mode=opts.get("destination_mode"),
                assume_yes=assume_yes,
            )
            if all(t.get("skipped") for t in topics_state):
                print("Nenhum tópico selecionado para clonar. Operação cancelada.")
                return

            content_protected = is_content_protected(client, origin_chat)
            if content_protected:
                color_print("\n[ ATENÇÃO ]", Colors.WARNING)
                print("Este chat tem proteção de conteúdo ativada!")
                print("O script tentará baixar e reenviar as mídias, o que pode ser mais lento.")
                print("Para melhor performance, desative 'Restringir salvamento de conteúdo' no chat original.\n")
                if assume_yes:
                    print("Continuando automaticamente (--yes).")
                else:
                    cont = ask_yes_no("Deseja continuar mesmo assim?", default="s")
                    if cont != "s":
                        print("Operação cancelada pelo usuário.")
                        return

            content_types = select_content_type(
                preset=opts.get("content_types"),
                assume_yes=assume_yes,
            )
            state = {
                'origin_chat': origin_chat,
                'topics': topics_state,
                'current_topic_index': 0,
                'destination_mode': destination_mode,
                'content_types': content_types,
                'last_run': datetime.now().isoformat(),
            }
            save_resume_state(state)

        should_download = content_protected
        if should_download:
            print("Modo download ativado (canal com proteção de conteúdo).")

        topics_state = state['topics']
        total_topics = len(topics_state)

        for topic_index, topic_entry in enumerate(topics_state):
            if topic_entry.get('done') or topic_entry.get('skipped'):
                continue

            state['current_topic_index'] = topic_index
            label = topic_entry.get('title') or (
                "Conversa inteira" if topic_entry.get('id') is None
                else f"Tópico {topic_entry.get('id')}"
            )
            color_print(f"\n=== [{topic_index + 1}/{total_topics}] Clonando: {label} ===", Colors.CYAN)

            destination_chat = _ensure_topic_destination(
                client, origin_chat, topic_entry,
                interactive=(not auto_resume and not assume_yes)
            )
            if destination_chat is None:
                state['last_run'] = datetime.now().isoformat()
                save_resume_state(state)
                continue

            if state.get('destination_mode') == 'forum':
                if not _ensure_destination_topic(
                    client, destination_chat, topic_entry,
                    interactive=(not auto_resume and not assume_yes)
                ):
                    state['last_run'] = datetime.now().isoformat()
                    save_resume_state(state)
                    continue
                state['last_run'] = datetime.now().isoformat()
                save_resume_state(state)

            destination_entity = _get_destination_entity(client, destination_chat)
            if destination_entity is None:
                logging.critical("Não foi possível obter entidade de destino após 5 tentativas.")
                raise SystemExit(1)

            if topic_entry.get('channel_name'):
                print(f"Canal de destino: {topic_entry['channel_name']} ({destination_chat})")

            status_text = f"[{topic_index + 1}/{total_topics}] {label}"
            _clone_topic(
                client, origin_chat, destination_chat, destination_entity,
                topic_entry, content_types, should_download,
                state, topic_index, status_text
            )

            topic_entry['done'] = True
            state['last_run'] = datetime.now().isoformat()
            save_resume_state(state)
            print(f"Tópico concluído: {label}")

        if all(t.get('done') or t.get('skipped') for t in topics_state):
            clean_temp_dir()
            delete_resume_state()
            color_print("\nClonagem concluída!", Colors.GREEN)

    except KeyboardInterrupt:
        _clean_terminal()
        print("\nInterrompido. Progresso salvo para retomada posterior.")

    finally:
        try:
            client.disconnect()
        except Exception:
            pass


if __name__ == "__main__":
    from lamensync_core.tui.app import run_app
    run_app(app_main=main)
