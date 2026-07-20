import os
import sys
import subprocess
import urllib.request
import urllib.error

# URL do version.txt no GitHub (raw)
REMOTE_VERSION_URL = "https://raw.githubusercontent.com/nissincjs/LamenSync/main/version.txt"


def get_current_version():
    """Lê a versão local do arquivo version.txt."""
    script_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    version_path = os.path.join(script_dir, "version.txt")
    try:
        with open(version_path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return "v0.0.0"


def get_remote_version():
    """Busca a versão remota no GitHub (version.txt raw). Retorna None se falhar."""
    try:
        req = urllib.request.Request(REMOTE_VERSION_URL, headers={"User-Agent": "LamenSync-Updater"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.read().decode("utf-8").strip()
    except Exception:
        return None


def check_for_updates():
    """
    Compara versão local com remota.
    Retorna:
        True  -> atualização foi feita (o script deve reiniciar)
        False -> já está atualizado ou não foi possível verificar
    """
    current = get_current_version()
    remote = get_remote_version()

    if remote is None:
        return False  # GitHub offline, segue normal

    if current == remote:
        return False  # Já atualizado

    # Versão diferente: precisa atualizar
    return True


def auto_update():
    """
    Executa git pull no diretório do script.
    Retorna:
        True  -> pull bem-sucedido
        False -> falha no pull
    """
    script_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    try:
        result = subprocess.run(
            ["git", "pull", "origin", "main"],
            cwd=script_dir,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode == 0:
            return True
        else:
            print(f"  [AVISO] git pull falhou: {result.stderr.strip()}")
            return False
    except FileNotFoundError:
        print("  [AVISO] git não encontrado no sistema. Atualização automática indisponível.")
        return False
    except subprocess.TimeoutExpired:
        print("  [AVISO] git pull excedeu o tempo limite.")
        return False
    except Exception as e:
        print(f"  [AVISO] Erro ao executar git pull: {e}")
        return False


def restart_script():
    """
    Reinicia o script no mesmo processo via os.execv,
    preservando o ambiente virtual atual.
    """
    print("\n[UPDATE] Reiniciando o script com a nova versão...\n")
    sys.stdout.flush()
    os.execv(sys.executable, [sys.executable] + sys.argv)