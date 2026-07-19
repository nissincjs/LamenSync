import os
import time
import logging
from telethon.tl.functions.channels import GetFullChannelRequest

def safe_reconnect(client, max_attempts=3):
    """Tenta reconectar com backoff exponencial"""
    for attempt in range(1, max_attempts + 1):
        try:
            client.disconnect()
            sleep_time = min(2 ** attempt, 30)  # Backoff exponencial (máx 30s)
            time.sleep(sleep_time)
            client.connect()
            if client.is_connected():
                print(f"Reconectado com sucesso (tentativa {attempt})")
                return True
        except Exception as e:
            logging.error(f"Tentativa {attempt} de reconexão falhou: {e}")
    return False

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
