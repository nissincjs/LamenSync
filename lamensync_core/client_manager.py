import os
import time
import logging
from telethon.tl.functions.channels import GetFullChannelRequest
from telethon.errors.rpcerrorlist import FloodWaitError


def safe_reconnect(client, max_attempts=10):
    """
    Tenta reconectar com backoff exponencial agressivo (até 10 tentativas).
    
    attempt 1: 2s, 2: 4s, 3: 8s, ..., 8+: 300s (5 min)
    """
    for attempt in range(1, max_attempts + 1):
        try:
            client.disconnect()
            sleep_time = min(2 ** attempt, 300)
            print(f"  [RECONNECT] Aguardando {sleep_time}s... (tentativa {attempt}/{max_attempts})")
            time.sleep(sleep_time)
            client.connect()
            if client.is_connected():
                print(f"  [RECONNECT] Reconectado com sucesso (tentativa {attempt})")
                return True
        except FloodWaitError as e:
            logging.warning(f"FloodWait durante reconexão: {e.seconds}s")
            time.sleep(e.seconds)
        except Exception as e:
            logging.error(f"Tentativa {attempt} de reconexão falhou: {e}")
    
    logging.critical(f"safe_reconnect: todas as {max_attempts} tentativas falharam")
    return False


def ensure_connected(client, destination_chat):
    """
    Garante que o cliente está conectado e retorna a entidade de destino.
    
    Se a conexão cair, tenta reconectar e reobtém a entidade.
    Nunca lança exceção — retorna (False, None) em caso de falha total.
    
    Returns:
        (True, entity) em caso de sucesso
        (False, None) em caso de falha
    """
    max_retries = 5
    
    for attempt in range(1, max_retries + 1):
        try:
            # Verifica conexão
            if not client.is_connected():
                print("  [ENSURE] Conexão perdida. Reconectando...")
                if not safe_reconnect(client, max_attempts=5):
                    if attempt < max_retries:
                        time.sleep(10)
                        continue
                    return False, None
            
            # Reobtém entidade de destino
            entity = client.get_input_entity(destination_chat)
            return True, entity
            
        except FloodWaitError as e:
            logging.warning(f"FloodWait em ensure_connected: {e.seconds}s")
            time.sleep(e.seconds)
        except Exception as e:
            logging.error(f"ensure_connected falhou (tentativa {attempt}/{max_retries}): {e}")
            if attempt < max_retries:
                time.sleep(5 * attempt)
    
    logging.critical("ensure_connected: todas as tentativas falharam")
    return False, None

def delete_session_files(session_name):
    """Exclui os arquivos de sessão do Telethon"""
    session_file = f"{session_name}.session"
    journal_file = f"{session_name}.session-journal"
    
    deleted_files = []
    
    if os.path.exists(session_file):
        try:
            os.remove(session_file)
            deleted_files.append(session_file)
        except Exception as e:
            logging.error(f"Erro ao excluir {session_file}: {e}")
    
    if os.path.exists(journal_file):
        try:
            os.remove(journal_file)
            deleted_files.append(journal_file)
        except Exception as e:
            logging.error(f"Erro ao excluir {journal_file}: {e}")
    
    return deleted_files

def is_content_protected(client, origin_chat_id):
    try:
        full_channel = client(GetFullChannelRequest(origin_chat_id))
        if hasattr(full_channel.full_chat, 'protected'):
            return bool(full_channel.full_chat.protected)
        return False
    except Exception as e:
        logging.error(f"Erro ao verificar proteção de conteúdo: {e}")
        return False
