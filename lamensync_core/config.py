import os
import sys
import json

# Diretório temporário para mídias
TEMP_DIR = "temp_media"
try:
    os.makedirs(TEMP_DIR, exist_ok=True)
except PermissionError:
    print("Erro: Sem permissão para criar diretório temporário.")
    sys.exit(1)

# Arquivo de estado para retomada
RESUME_FILE = "resume_state.json"

# Parâmetros ajustáveis via variáveis de ambiente
MESSAGE_DELAY_TEXT = float(os.getenv("MESSAGE_DELAY_TEXT", "2.0"))  # Texto puro é mais leve
MESSAGE_DELAY_MEDIA = float(os.getenv("MESSAGE_DELAY_MEDIA", "3.0"))  # Mídia precisa de 3s seguro
BATCH_SIZE = int(os.getenv("BATCH_SIZE", "100"))
RECONNECT_EVERY_N = int(os.getenv("RECONNECT_EVERY_N", "500"))
RECONNECT_SLEEP = float(os.getenv("RECONNECT_SLEEP", "2.0"))
BATCH_DELAY = float(os.getenv("BATCH_DELAY", "0.3"))  # Pausa leve entre lotes

# Barra de progresso
PROGRESS_UPDATE_EVERY_MSGS = 5
PROGRESS_UPDATE_EVERY_SECS = 0.25

def get_api_credentials():
    # Tentar ler de variáveis de ambiente primeiro
    api_id = os.getenv("TELEGRAM_API_ID")
    api_hash = os.getenv("TELEGRAM_API_HASH")
    
    if api_id and api_hash:
        print("Credenciais carregadas das variáveis de ambiente.")
        return int(api_id), api_hash
    
    # Fallback para config.json
    config_path = "config.json"
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as file:
                credentials = json.load(file)
                print("Credenciais carregadas do arquivo.")
                return int(credentials["api_id"]), credentials["api_hash"]
        except Exception as e:
            print(f"Erro ao ler config.json: {e}")
    
    # Se não houver credenciais, pedir ao usuário
    api_id = input("Digite seu API ID: ").strip()
    api_hash = input("Digite seu API Hash: ").strip()
    if not api_id or not api_hash:
        print("API ID ou API Hash inválidos!")
        raise SystemExit(1)
    
    # Salvar em config.json
    try:
        with open(config_path, "w", encoding="utf-8") as file:
            json.dump({"api_id": int(api_id), "api_hash": api_hash}, file)
            print("Credenciais salvas com sucesso.")
    except Exception as e:
        print(f"Aviso: Não foi possível salvar credenciais: {e}")
    
    return int(api_id), api_hash
