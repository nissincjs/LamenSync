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
from lamensync_core.ui_helpers import Colors, color_print, print_header, print_info
from lamensync_core.time_estimator import TimeEstimator
from lamensync_core.client_manager import safe_reconnect, ensure_connected, delete_session_files, is_content_protected
from lamensync_core.menu_finder import get_menu_from_channel
from lamensync_core.state_manager import (
    save_resume_state, load_resume_state, delete_resume_state,
    display_resume_state, get_destination_option
)
from lamensync_core.content_handler import get_chat_input, select_content_type
from lamensync_core.progress_renderer import render_progress, count_to_process, create_progress_callback
from lamensync_core.cloner import clean_temp_dir, get_messages_safely, send_with_retries, download_media_resumable, extract_telegram_thumb, generate_video_thumbnail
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
            return  # nunca chega aqui (os.execv substitui o processo)
        else:
            print("Não foi possível atualizar automaticamente.")
            print("Execute 'git pull' manualmente ou continue com a versão atual.\n")
    else:
        print(f"Você está na versão mais recente.\n")

    print_info()

    api_id, api_hash = get_api_credentials()
    session_name = "lamensync_session"
    
    # Loop para lidar com possíveis erros de sessão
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
                
            # Se chegou aqui, a conexão foi bem-sucedida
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
        # Verificar se há um estado salvo
        state = load_resume_state()
        
        if state:
            display_resume_state(state)
            print("Deseja retomar a clonagem de onde parou?")
            print("1 - Sim, retomar")
            print("2 - Não, começar nova clonagem")
            
            choice = input("Escolha uma opção (1-2): ").strip()
            
            if choice == "1":
                # Retomar clonagem
                origin_chat = state['origin_chat']
                topic_id = state.get('topic_id')
                destination_chat, channel_name, channel_description, is_resuming = get_destination_option(client, origin_chat, topic_id, state)
                content_types = state.get('content_types', ["text", "photo", "video", "audio", "document", "sticker"])
                last_id = state['last_id']
                scanned = state['scanned']
                cloned = state['cloned']
                ignored = state['ignored']
                errors = state['errors']
                menu_found = state.get('menu_found', False)
                
                print(f"\nRetomando clonagem da mensagem {last_id}...")
            else:
                # Começar nova clonagem
                delete_resume_state()
                origin_chat, topic_id = get_chat_input()
                destination_chat, channel_name, channel_description, is_resuming = get_destination_option(client, origin_chat, topic_id, None)
                
                if is_content_protected(client, origin_chat):
                    color_print("\n[ ATENÇÃO ]", Colors.WARNING)
                    print("Este chat tem proteção de conteúdo ativada!")
                    print("O script tentará baixar e reenviar as mídias, o que pode ser mais lento.")
                    print("Para melhor performance, desative 'Restringir salvamento de conteúdo' no chat original.\n")
                    cont = input("Deseja continuar mesmo assim? (s/n): ").strip().lower()
                    if cont not in ("s", "sim", "y", "yes"):
                        print("Operação cancelada pelo usuário.")
                        return
                
                content_types = select_content_type()
                last_id = 0
                scanned = 0
                cloned = 0
                ignored = 0
                errors = 0
                menu_found = False
        else:
            # Não há estado salvo, começar nova clonagem
            origin_chat, topic_id = get_chat_input()
            destination_chat, channel_name, channel_description, is_resuming = get_destination_option(client, origin_chat, topic_id, None)
            
            if is_content_protected(client, origin_chat):
                color_print("\n[ ATENÇÃO ]", Colors.WARNING)
                print("Este chat tem proteção de conteúdo ativada!")
                print("O script tentará baixar e reenviar as mídias, o que pode ser mais lento.")
                print("Para melhor performance, desative 'Restringir salvamento de conteúdo' no chat original.\n")
                cont = input("Deseja continuar mesmo assim? (s/n): ").strip().lower()
                if cont not in ("s", "sim", "y", "yes"):
                    print("Operação cancelada pelo usuário.")
                    return
            
            content_types = select_content_type()
            last_id = 0
            scanned = 0
            cloned = 0
            ignored = 0
            errors = 0
            menu_found = False

        # Obter entidade de destino com retry
        destination_entity = None
        for _ in range(5):
            try:
                destination_entity = client.get_input_entity(destination_chat)
                break
            except Exception as e:
                logging.error(f"Erro ao obter entidade de destino: {e}")
                time.sleep(5)
        if destination_entity is None:
            logging.critical("Não foi possível obter entidade de destino após 5 tentativas.")
            raise SystemExit(1)
        
        # Verificar se o canal de origem tem proteção de conteúdo
        content_protected = is_content_protected(client, origin_chat)
        should_download = content_protected
        if should_download:
            print("Modo download ativado (canal com proteção de conteúdo).")
        
        menu, menu_id = get_menu_from_channel(client, origin_chat, topic_id)
        
        # Contar mensagens com retry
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
        status_text = ""
        
        # Inicializar estimador de tempo
        estimator = TimeEstimator()

        render_progress(scanned, total_to_scan, cloned, ignored, errors, start_ts, status_text, estimator)

        # Loop principal blindado: nunca quebra com erro de rede
        batch_fail_count = 0
        while True:
            # Usar a função segura para obter mensagens
            batch = get_messages_safely(client, origin_chat, topic_id, last_id, BATCH_SIZE)
            if not batch:
                # Pode ser erro de rede — não quebra, tenta de novo
                batch_fail_count += 1
                wait = min(batch_fail_count * 10, 120)
                logging.warning(f"Batch vazio (tentativa {batch_fail_count}). Aguardando {wait}s...")
                print(f"\n[RETRY] Falha ao obter mensagens. Tentando novamente em {wait}s...")
                time.sleep(wait)
                # Verifica conexão e reconecta se necessário
                ok, new_entity = ensure_connected(client, destination_chat)
                if ok:
                    destination_entity = new_entity
                    batch_fail_count = 0
                continue
            batch_fail_count = 0  # Reset ao conseguir batch

            # Pausa entre lotes (apenas para modo download)
            if scanned > 0 and should_download:
                time.sleep(BATCH_DELAY)

            batch.sort(key=lambda m: m.id)

            for message in batch:
                try:
                    will_clone = not isinstance(message, MessageService)
                    message_start_time = time.time()
                    message_type = "unknown"

                    if will_clone:
                        scanned += 1
                        msg_ctx = f"Msg {scanned}/{total_to_scan}"
                        _cb = lambda action: create_progress_callback(action, msg_ctx)
                        caption = ""
                        entities = None
                        if getattr(message, "caption", None):
                            caption = message.caption or ""
                            entities = message.caption_entities or []
                        elif getattr(message, "message", None):
                            caption = message.message or ""
                            entities = message.entities or []
                        elif getattr(message, "text", None):
                            caption = message.text or ""
                            entities = message.entities or []

                        sent = False

                        def _send_media(media, supports_streaming=False, thumb=None):
                            action = "Upload" if isinstance(media, str) else "Sending"
                            cb = _cb(action)
                            kwargs = dict(
                                caption=caption,
                                supports_streaming=supports_streaming,
                                progress_callback=cb
                            )
                            if entities:
                                kwargs["formatting_entities"] = entities
                            if thumb:
                                kwargs["thumb"] = thumb
                            return client.send_file(
                                destination_entity,
                                media,
                                **kwargs
                            )

                        # FOTO
                        if not sent and "photo" in content_types and getattr(message, "photo", None):
                            message_type = "photo"
                            if should_download:
                                try:
                                    p = download_media_resumable(client, message.id, message.photo, progress_callback=_cb("Download"))
                                    if p:
                                        send_with_retries(lambda: _send_media(p))
                                        sent = True
                                except Exception as de:
                                    errors += 1
                                    logging.error(f"Erro baixar/reenviar foto privada {message.id}: {de}")
                            else:
                                try:
                                    send_with_retries(lambda: _send_media(message.photo))
                                    sent = True
                                except Exception as e:
                                    if "protected" in str(e).lower() or "restricted" in str(e).lower():
                                        try:
                                            p = download_media_resumable(client, message.id, message.photo, progress_callback=_cb("Download"))
                                            if p:
                                                send_with_retries(lambda: _send_media(p))
                                                sent = True
                                        except Exception as de:
                                            errors += 1
                                            logging.error(f"Erro baixar/reenviar foto {message.id}: {de}")
                                    else:
                                        errors += 1
                                        logging.error(f"Erro enviando foto {message.id}: {e}")

                        # VÍDEO
                        if not sent and "video" in content_types and getattr(message, "video", None):
                            message_type = "video"
                            doc_attrs = getattr(message.video, 'attributes', None)
                            video_thumb = None

                            if should_download:
                                try:
                                    p = download_media_resumable(client, message.id, message.video, progress_callback=_cb("Download"))
                                    if p:
                                        # Tenta extrair thumb nativa, fallback para ffmpeg
                                        video_thumb = extract_telegram_thumb(client, message.id, message.video)
                                        if not video_thumb:
                                            video_thumb = generate_video_thumbnail(p, message.id)
                                        # Envia como vídeo com streaming e thumbnail
                                        send_with_retries(lambda: client.send_file(
                                            destination_entity,
                                            p,
                                            caption=caption,
                                            formatting_entities=entities if entities else None,
                                            supports_streaming=True,
                                            thumb=video_thumb,
                                            attributes=doc_attrs,
                                            progress_callback=_cb("Upload")
                                        ))
                                        sent = True
                                except Exception as de:
                                    errors += 1
                                    logging.error(f"Erro baixar/reenviar vídeo privado {message.id}: {de}")
                            else:
                                try:
                                    send_with_retries(lambda: _send_media(message.video, True, thumb=video_thumb))
                                    sent = True
                                except Exception as e:
                                    if "protected" in str(e).lower() or "restricted" in str(e).lower():
                                        try:
                                            p = download_media_resumable(client, message.id, message.video, progress_callback=_cb("Download"))
                                            if p:
                                                video_thumb = extract_telegram_thumb(client, message.id, message.video)
                                                if not video_thumb:
                                                    video_thumb = generate_video_thumbnail(p, message.id)
                                                send_with_retries(lambda: client.send_file(
                                                    destination_entity,
                                                    p,
                                                    caption=caption,
                                                    formatting_entities=entities if entities else None,
                                                    supports_streaming=True,
                                                    thumb=video_thumb,
                                                    attributes=doc_attrs,
                                                    progress_callback=_cb("Upload")
                                                ))
                                                sent = True
                                        except Exception as de:
                                            errors += 1
                                            logging.error(f"Erro baixar/reenviar vídeo {message.id}: {de}")
                                    else:
                                        errors += 1
                                        logging.error(f"Erro enviando vídeo {message.id}: {e}")

                        # ÁUDIO
                        if not sent and "audio" in content_types and getattr(message, "audio", None):
                            message_type = "audio"
                            if should_download:
                                try:
                                    p = download_media_resumable(client, message.id, message.audio, progress_callback=_cb("Download"))
                                    if p:
                                        send_with_retries(lambda: _send_media(p))
                                        sent = True
                                except Exception as de:
                                    errors += 1
                                    logging.error(f"Erro baixar/reenviar áudio privado {message.id}: {de}")
                            else:
                                try:
                                    send_with_retries(lambda: _send_media(message.audio))
                                    sent = True
                                except Exception as e:
                                    if "protected" in str(e).lower() or "restricted" in str(e).lower():
                                        try:
                                            p = download_media_resumable(client, message.id, message.audio, progress_callback=_cb("Download"))
                                            if p:
                                                send_with_retries(lambda: _send_media(p))
                                                sent = True
                                        except Exception as de:
                                            errors += 1
                                            logging.error(f"Erro baixar/reenviar áudio {message.id}: {de}")
                                    else:
                                        errors += 1
                                        logging.error(f"Erro enviando áudio {message.id}: {e}")

                        # DOCUMENTO
                        if not sent and "document" in content_types and getattr(message, "document", None):
                            message_type = "document"
                            if should_download:
                                try:
                                    p = download_media_resumable(client, message.id, message.document, progress_callback=_cb("Download"))
                                    if p:
                                        send_with_retries(lambda: _send_media(p))
                                        sent = True
                                except Exception as de:
                                    errors += 1
                                    logging.error(f"Erro baixar/reenviar documento privado {message.id}: {de}")
                            else:
                                try:
                                    send_with_retries(lambda: _send_media(message.document))
                                    sent = True
                                except Exception as e:
                                    if "protected" in str(e).lower() or "restricted" in str(e).lower():
                                        try:
                                            p = download_media_resumable(client, message.id, message.document, progress_callback=_cb("Download"))
                                            if p:
                                                send_with_retries(lambda: _send_media(p))
                                                sent = True
                                        except Exception as de:
                                            errors += 1
                                            logging.error(f"Erro baixar/reenviar documento {message.id}: {de}")
                                    else:
                                        errors += 1
                                        logging.error(f"Erro enviando documento {message.id}: {e}")

                        # STICKER
                        if not sent and "sticker" in content_types and getattr(message, "sticker", None):
                            message_type = "sticker"
                            if should_download:
                                try:
                                    p = download_media_resumable(client, message.id, message.sticker, progress_callback=_cb("Download"))
                                    if p:
                                        send_with_retries(lambda: client.send_file(destination_entity, p))
                                        sent = True
                                except Exception as de:
                                    errors += 1
                                    logging.error(f"Erro baixar/reenviar sticker privado {message.id}: {de}")
                            else:
                                try:
                                    send_with_retries(lambda: client.send_file(destination_entity, message.sticker))
                                    sent = True
                                except Exception as e:
                                    if "protected" in str(e).lower() or "restricted" in str(e).lower():
                                        try:
                                            p = download_media_resumable(client, message.id, message.sticker, progress_callback=_cb("Download"))
                                            if p:
                                                send_with_retries(lambda: client.send_file(destination_entity, p))
                                                sent = True
                                        except Exception as de:
                                            errors += 1
                                            logging.error(f"Erro baixar/reenviar sticker {message.id}: {de}")
                                    else:
                                        errors += 1
                                        logging.error(f"Erro enviando sticker {message.id}: {e}")

                        # TEXTO
                        if not sent and "text" in content_types and caption:
                            message_type = "text"
                            def _send_text():
                                if entities:
                                    return client.send_message(destination_entity, caption, formatting_entities=entities)
                                else:
                                    return client.send_message(destination_entity, caption)
                            try:
                                send_with_retries(_send_text)
                                sent = True
                            except Exception as e:
                                errors += 1
                                logging.error(f"Erro enviando texto {message.id}: {e}")

                        # FALLBACK mídia genérica
                        if not sent and getattr(message, "media", None):
                            if should_download:
                                try:
                                    p = download_media_resumable(client, message.id, message.media, progress_callback=_cb("Download"))
                                    if p:
                                        send_with_retries(lambda: _send_media(p))
                                        sent = True
                                except Exception as de:
                                    errors += 1
                                    logging.error(f"Erro baixar/reenviar mídia privada {message.id}: {de}")
                            else:
                                try:
                                    send_with_retries(lambda: _send_media(message.media))
                                    sent = True
                                except Exception as e:
                                    if "protected" in str(e).lower() or "restricted" in str(e).lower():
                                        try:
                                            p = download_media_resumable(client, message.id, message.media, progress_callback=_cb("Download"))
                                            if p:
                                                send_with_retries(lambda: _send_media(p))
                                                sent = True
                                        except Exception as de:
                                            errors += 1
                                            logging.error(f"Erro baixar/reenviar mídia {message.id}: {de}")
                                    else:
                                        errors += 1
                                        logging.error(f"Erro enviando mídia genérica {message.id}: {e}")

                        if sent:
                            cloned += 1
                            # Limpeza do arquivo baixado após envio bem-sucedido
                            clean_temp_dir()
                        else:
                            ignored += 1

                        # Delay dinâmico: texto 2s, mídia/download 3s
                        msg_delay = MESSAGE_DELAY_TEXT if message_type == "text" else MESSAGE_DELAY_MEDIA
                        time.sleep(msg_delay)
                    else:
                        ignored += 1

                    last_id = message.id
                    processed_since_reconnect += 1

                    if menu_id and message.id == menu_id:
                        menu_found = True

                    # Calcular tempo de processamento da mensagem e adicionar ao estimador
                    message_processing_time = time.time() - message_start_time
                    estimator.add_message(message_type, message_processing_time)

                    # Salvar estado após CADA mensagem processada
                    state = {
                        'origin_chat': origin_chat,
                        'topic_id': topic_id,
                        'destination_chat': destination_chat,
                        'channel_name': channel_name,
                        'channel_description': channel_description,
                        'last_id': last_id,
                        'scanned': scanned,
                        'cloned': cloned,
                        'ignored': ignored,
                        'errors': errors,
                        'content_types': content_types,
                        'menu_found': menu_found,
                        'last_run': datetime.now().isoformat()
                    }
                    save_resume_state(state)

                    if processed_since_reconnect >= RECONNECT_EVERY_N:
                        if not safe_reconnect(client):
                            print("Falha ao reconectar.")
                            break
                        destination_entity = client.get_input_entity(destination_chat)
                        processed_since_reconnect = 0

                    now = time.time()
                    if (scanned % PROGRESS_UPDATE_EVERY_MSGS == 0) or (now - last_render >= PROGRESS_UPDATE_EVERY_SECS):
                        render_progress(scanned, total_to_scan, cloned, ignored, errors, start_ts, estimator=estimator)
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
                except RPCError as e:
                    errors += 1
                    logging.error(f"Erro RPC: {e}")
                except Exception as e:
                    errors += 1
                    logging.error(f"Erro ao processar mensagem {getattr(message,'id',None)}: {e}")

        render_progress(scanned, total_to_scan, cloned, ignored, errors, start_ts, estimator=estimator)
        sys.stdout.write("\n")
        sys.stdout.flush()

        if menu and not menu_found:
            try:
                client.send_message(destination_entity, menu)
                print("Menu adicionado ao final do canal clonado.")
            except Exception as e:
                logging.error(f"Erro ao enviar menu: {e}")

        clean_temp_dir()
        delete_resume_state()  # Excluir estado ao finalizar com sucesso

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