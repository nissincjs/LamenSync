import os
import sys
import subprocess

# Verificar e iniciar automaticamente no ambiente virtual (.venv)
def bootstrap_venv():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    venv_dir = os.path.join(script_dir, ".venv")
    
    # Verifica se já está rodando no .venv correto
    in_venv = sys.prefix != sys.base_prefix
    if in_venv and os.path.abspath(sys.prefix) == os.path.abspath(venv_dir):
        return

    # Mensagem única e limpa
    print("\u2699 Preparando ambiente...", flush=True)
    
    # Criar .venv se não existir
    if not os.path.exists(venv_dir):
        subprocess.check_call(
            [sys.executable, "-m", "venv", venv_dir],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        
    # Caminhos para python/pip do .venv
    if os.name == "nt":
        venv_python = os.path.join(venv_dir, "Scripts", "python.exe")
        venv_pip = os.path.join(venv_dir, "Scripts", "pip.exe")
    else:
        venv_python = os.path.join(venv_dir, "bin", "python")
        venv_pip = os.path.join(venv_dir, "bin", "pip")
        
    # Instalar dependências silenciosamente
    requirements_path = os.path.join(script_dir, "requirements.txt")
    if os.path.exists(requirements_path):
        subprocess.check_call(
            [venv_pip, "install", "-r", requirements_path],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        
    # Reiniciar no .venv
    args = [venv_python] + sys.argv
    if os.name == "nt":
        sys.exit(subprocess.run(args).returncode)
    else:
        os.execv(venv_python, args)

# Auto inicializar o .venv
bootstrap_venv()

import logging
import shutil
import time
import os
import atexit
from datetime import datetime

import colorama
colorama.init(autoreset=True)

from telethon.sync import TelegramClient
from telethon.errors.rpcerrorlist import FloodWaitError, RPCError, AuthKeyDuplicatedError
from telethon.tl.types import MessageService

# Configuração de logging
logging.basicConfig(
    filename="erros.log",
    level=logging.ERROR,
    format="%(asctime)s - %(levelname)s - %(message)s"
)

# Importações dos módulos refatorados
from lamensync_core.config import (
    TEMP_DIR, BATCH_SIZE, BATCH_DELAY, MESSAGE_DELAY_TEXT, MESSAGE_DELAY_MEDIA,
    RECONNECT_EVERY_N, PROGRESS_UPDATE_EVERY_MSGS, PROGRESS_UPDATE_EVERY_SECS, get_api_credentials
)
from lamensync_core.ui_helpers import Colors, color_print, print_header, print_info, timed_input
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
from lamensync_core.progress_renderer import render_progress, count_to_process, create_progress_callback
from lamensync_core.cloner import (
    clean_temp_dir, get_messages_safely, send_with_retries,
    download_media_resumable, extract_telegram_thumb, generate_video_thumbnail,
    send_media_robust, PermanentMediaError, get_unsupported_media_reason,
    is_webpage_media,
)
from lamensync_core.media_fallback import try_public_web_download
from lamensync_core.text_utils import utf16_len, split_text_entities, MEDIA_CAPTION_LIMIT, TEXT_LIMIT
from lamensync_core.updater import check_for_updates, auto_update, restart_script, get_current_version


def _clean_terminal():
    """Limpa a linha atual do terminal - chamado no exit e Ctrl+C"""
    sys.stdout.write("\r\033[K")
    sys.stdout.flush()


def _shutdown_gracefully():
    """Safety net: limpa o terminal em qualquer saida abrupta"""
    _clean_terminal()
    print("\nEncerrado.")


atexit.register(_shutdown_gracefully)


def _ensure_topic_destination(client, origin_chat, topic_entry, interactive=True):
    """Garante que o topico tenha um canal de destino. Cria sob demanda se preciso."""
    tid = topic_entry.get('id')
    label = topic_entry.get('title') or ("Conversa inteira" if tid is None else f"Tópico {tid}")

    if topic_entry.get('destination_chat'):
        return topic_entry['destination_chat']

    print(f"Criando canal de destino para: {label}...")
    destination = create_destination_channel(client, origin_chat, tid, fail_soft=True)
    if not destination:
        if interactive:
            try:
                resp = input(f"Não foi possível criar o canal para '{label}'. "
                             "Pular este tópico e continuar? (s/n): ").strip().lower()
            except EOFError:
                resp = 's'
            if resp in ('s', 'sim', 'y', 'yes'):
                topic_entry['skipped'] = True
                topic_entry['done'] = True
                return None
            raise SystemExit(1)
        print(f"[AVISO] Falha ao criar canal para '{label}'. Pulando tópico.")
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
    print(f"Criando tópico '{title}' no supergrupo de destino...")
    dest_topic_id = create_destination_topic(
        client, dest_chat, title,
        closed=bool(topic_entry.get('closed', False)),
        fail_soft=True,
    )
    if not dest_topic_id:
        if interactive:
            try:
                resp = input(f"Não foi possível criar o tópico '{title}'. "
                             "Pular este tópico e continuar? (s/n): ").strip().lower()
            except EOFError:
                resp = 's'
            if resp in ('s', 'sim', 'y', 'yes'):
                topic_entry['skipped'] = True
                topic_entry['done'] = True
                return False
            raise SystemExit(1)
        print(f"[AVISO] Falha ao criar o tópico '{title}'. Pulando tópico.")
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
    print(f"Mensagens a processar: {total_to_scan}")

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
            print(f"\n[RETRY] Falha ao obter mensagens. Tentando novamente em {wait}s...")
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

                    media_caption = caption
                    media_entities = entities
                    extra_text_chunks = []
                    caption_safe_limit = max(100, MEDIA_CAPTION_LIMIT - 24)
                    if caption and utf16_len(caption) > caption_safe_limit:
                        media_caption = ""
                        media_entities = []
                        extra_text_chunks = split_text_entities(
                            caption, entities or [], TEXT_LIMIT
                        )
                        logging.warning(
                            f"Legenda da msg {message.id} excede {caption_safe_limit} "
                            f"unidades; enviando mídia sem legenda e texto em "
                            f"{len(extra_text_chunks)} bloco(s)."
                        )
                        print(f"\n  [LEGENDA LONGA] Msg {message.id}: mídia será enviada sem "
                              f"legenda e o texto em {len(extra_text_chunks)} mensagem(ns).")

                    unsupported_reason = get_unsupported_media_reason(message)
                    webpage_media = is_webpage_media(message)
                    skip_media = bool(unsupported_reason) or webpage_media

                    sent = False
                    media_attempted = None
                    if unsupported_reason:
                        logging.warning(f"Mídia não suportada ({unsupported_reason}) na msg {message.id}; "
                                        f"tentando fallback público.")
                        print(f"\n  [AVISO] Mídia não suportada ({unsupported_reason}) na msg {message.id}; "
                              f"tentando fallback web...")
                        if _send_via_public_fallback(
                            client, origin_chat, message.id, destination_entity,
                            media_caption, media_entities, destination_topic_id
                        ):
                            sent = True
                            message_type = "web_fallback"
                            logging.info(f"Msg {message.id} clonada via fallback web público.")

                    def _make_forward_fn(media_attr, **extra_kwargs):
                        def fn():
                            kwargs = dict(caption=media_caption, supports_streaming=extra_kwargs.get('supports_streaming', False), progress_callback=_cb("Sending"))
                            if media_entities:
                                kwargs["formatting_entities"] = media_entities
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
                            kwargs = dict(caption=media_caption, supports_streaming=extra_kwargs.get('supports_streaming', False), progress_callback=_cb("Upload"))
                            if media_entities:
                                kwargs["formatting_entities"] = media_entities
                            if extra is not None:
                                kwargs["thumb"] = extra
                            elif extra_kwargs.get("thumb"):
                                kwargs["thumb"] = extra_kwargs["thumb"]
                            if extra_kwargs.get("attributes"):
                                kwargs["attributes"] = extra_kwargs["attributes"]
                            if destination_topic_id is not None:
                                kwargs["reply_to"] = destination_topic_id
                            return client.send_file(destination_entity, filepath, **kwargs)
                        return fn

                    def _make_download_fn(media_attr):
                        def fn():
                            return download_media_resumable(client, message.id, media_attr, progress_callback=_cb("Download"))
                        return fn

                    # FOTO
                    if not sent and not skip_media and "photo" in content_types and getattr(message, "photo", None):
                        message_type = "photo"
                        media_attempted = True
                        sent, err, destination_entity = send_media_robust(
                            client, destination_entity, origin_chat, message,
                            caption, entities, should_download,
                            _make_forward_fn(message.photo),
                            _make_upload_fn(),
                            _make_download_fn(message.photo),
                            topic_id
                        )
                        errors += err

                    # VÍDEO
                    if not sent and not skip_media and "video" in content_types and getattr(message, "video", None):
                        message_type = "video"
                        media_attempted = True
                        doc_attrs = getattr(message.video, 'attributes', None)

                        def _download_and_prep_video():
                            p = download_media_resumable(client, message.id, message.video, progress_callback=_cb("Download"))
                            if not p:
                                return None
                            nonlocal_video_thumb = extract_telegram_thumb(client, message.id, message.video)
                            if not nonlocal_video_thumb:
                                nonlocal_video_thumb = generate_video_thumbnail(p, message.id)
                            return p, nonlocal_video_thumb

                        sent, err, destination_entity = send_media_robust(
                            client, destination_entity, origin_chat, message,
                            caption, entities, should_download,
                            _make_forward_fn(message.video, supports_streaming=True, attributes=doc_attrs),
                            _make_upload_fn(supports_streaming=True, attributes=doc_attrs),
                            _download_and_prep_video,
                            topic_id
                        )
                        errors += err

                    # ÁUDIO
                    if not sent and not skip_media and "audio" in content_types and getattr(message, "audio", None):
                        message_type = "audio"
                        media_attempted = True
                        sent, err, destination_entity = send_media_robust(
                            client, destination_entity, origin_chat, message,
                            caption, entities, should_download,
                            _make_forward_fn(message.audio),
                            _make_upload_fn(),
                            _make_download_fn(message.audio),
                            topic_id
                        )
                        errors += err

                    # DOCUMENTO
                    if not sent and not skip_media and "document" in content_types and getattr(message, "document", None):
                        message_type = "document"
                        media_attempted = True
                        sent, err, destination_entity = send_media_robust(
                            client, destination_entity, origin_chat, message,
                            caption, entities, should_download,
                            _make_forward_fn(message.document),
                            _make_upload_fn(),
                            _make_download_fn(message.document),
                            topic_id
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
                        sent, err, destination_entity = send_media_robust(
                            client, destination_entity, origin_chat, message,
                            media_caption, media_entities, should_download,
                            _make_forward_fn(message.media),
                            _make_upload_fn(),
                            _make_download_fn(message.media),
                            topic_id
                        )
                        errors += err

                    # TEXTO (apenas mensagens puramente de texto, sem midia)
                    if not sent and "text" in content_types and caption and not media_attempted:
                        message_type = "text"
                        text_chunks = extra_text_chunks or split_text_entities(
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
                        print("Falha ao reconectar.")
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
                print(f"\n  [AVISO] Mídia inválida na msg {getattr(message, 'id', None)}; "
                      f"tentando fallback web...")
                fallback_ok = False
                if will_clone:
                    fb_caption = media_caption
                    fb_entities = media_entities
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
    sys.stdout.write("\n")
    sys.stdout.flush()

    if menu and not topic_entry.get('menu_found'):
        try:
            if destination_topic_id is not None:
                client.send_message(destination_entity, menu, reply_to=destination_topic_id)
            else:
                client.send_message(destination_entity, menu)
            print("Menu adicionado ao final do canal clonado.")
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


def main():
    print_header()

    # --- Verificação de ffmpeg ---
    if not shutil.which("ffmpeg"):
        color_print("[AVISO]", Colors.WARNING)
        print("ffmpeg não encontrado no sistema.")
        print("  Miniaturas de vídeo não serão geradas (os vídeos ainda serão enviados).")
        print("  Instale com: sudo apt install ffmpeg\n")

    # --- Verificação de atualizações ---
    print(f"Verificando atualizações...")
    if check_for_updates():
        current = get_current_version()
        print(f"Nova versão disponível! Atualizando...")
        if auto_update():
            restart_script()
            return
        else:
            print("Não foi possível atualizar automaticamente.")
            print("Execute 'git pull' manualmente ou continue com a versão atual.\n")
    else:
        print(f"Você está na versão mais recente.\n")

    print_info()

    api_id, api_hash = get_api_credentials()
    session_name = "lamensync_session"

    max_session_attempts = 3
    session_attempt = 0

    while session_attempt < max_session_attempts:
        session_attempt += 1
        client = TelegramClient(session_name, api_id, api_hash)

        try:
            print(f"Conectando...")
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
        auto_resume = os.getenv("LAMENSYNC_AUTO_RESUME", "0") == "1"
        saved_state = load_resume_state()

        resuming = False
        if saved_state:
            display_resume_state(saved_state)
            if auto_resume:
                print("[SUPERVISOR] Retomando automaticamente...")
                resuming = True
            else:
                print("Deseja retomar a clonagem de onde parou?")
                print("1 - Sim, retomar")
                print("2 - Não, começar nova clonagem")
                choice = timed_input("Escolha uma opção (1-2): ", timeout=120, default="1")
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

            origin_chat, selected_topics = get_chat_input(client)
            if selected_topics:
                topics_state = [make_topic_entry(t) for t in selected_topics]
            else:
                topics_state = [make_topic_entry({"id": None, "title": None})]

            destination_mode = configure_destinations(client, origin_chat, topics_state)
            if all(t.get("skipped") for t in topics_state):
                print("Nenhum tópico selecionado para clonar. Operação cancelada.")
                return

            content_protected = is_content_protected(client, origin_chat)
            if content_protected:
                color_print("\n[ ATENÇÃO ]", Colors.WARNING)
                print("Este chat tem proteção de conteúdo ativada!")
                print("O script tentará baixar e reenviar as mídias, o que pode ser mais lento.")
                print("Para melhor performance, desative 'Restringir salvamento de conteúdo' no chat original.\n")
                cont = input("Deseja continuar mesmo assim? (s/n): ").strip().lower()
                if cont not in ("s", "sim", "y", "yes"):
                    print("Operação cancelada pelo usuário.")
                    return

            content_types = select_content_type()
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
                client, origin_chat, topic_entry, interactive=not auto_resume
            )
            if destination_chat is None:
                state['last_run'] = datetime.now().isoformat()
                save_resume_state(state)
                continue

            if state.get('destination_mode') == 'forum':
                if not _ensure_destination_topic(
                    client, destination_chat, topic_entry, interactive=not auto_resume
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
    from lamensync_core.supervisor import supervised_main
    supervised_main(main)
