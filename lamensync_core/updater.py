import os
import sys
import subprocess
import urllib.request
import urllib.error

# URL do version.txt no GitHub (raw)
REMOTE_VERSION_URL = "https://raw.githubusercontent.com/nissincjs/LamenSync/main/version.txt"


def _script_dir():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _run_git(args, timeout=10):
    try:
        return subprocess.run(
            ["git"] + args,
            cwd=_script_dir(),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except Exception:
        return None


def get_current_version():
    """Lê a versão local do arquivo version.txt."""
    version_path = os.path.join(_script_dir(), "version.txt")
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


def _git_output(result):
    if result is None:
        return None
    out = (result.stdout or "").strip()
    return out or None


def get_update_info():
    """Verifica se há atualização disponível no GitHub.

    Preferência: git fetch + comparação de commits com origin/main.
    Fallback: comparação de version.txt local com o remoto.
    Retorna dict ou None se não foi possível verificar.
    """
    local_version = get_current_version()

    inside = _run_git(["rev-parse", "--is-inside-work-tree"])
    if inside is not None and inside.returncode == 0 and (inside.stdout or "").strip() == "true":
        fetch = _run_git(["fetch", "origin", "main"], timeout=15)
        if fetch is not None and fetch.returncode == 0:
            local_res = _run_git(["rev-parse", "--short", "HEAD"])
            remote_res = _run_git(["rev-parse", "--short", "origin/main"])
            local_commit = _git_output(local_res)
            remote_commit = _git_output(remote_res)
            if local_commit and remote_commit:
                if local_commit == remote_commit:
                    return {
                        "available": False,
                        "local_version": local_version,
                        "remote_version": local_version,
                        "local_commit": local_commit,
                        "remote_commit": remote_commit,
                        "summary": None,
                    }
                remote_version_res = _run_git(["show", "origin/main:version.txt"])
                remote_version = _git_output(remote_version_res) or local_version
                summary_res = _run_git(["log", "-1", "--pretty=%s", "origin/main"])
                summary = _git_output(summary_res)
                return {
                    "available": True,
                    "local_version": local_version,
                    "remote_version": remote_version,
                    "local_commit": local_commit,
                    "remote_commit": remote_commit,
                    "summary": summary,
                }

    # Fallback: version.txt remoto via HTTP
    remote = get_remote_version()
    if remote is None:
        return None
    return {
        "available": remote != local_version,
        "local_version": local_version,
        "remote_version": remote,
        "local_commit": None,
        "remote_commit": None,
        "summary": None,
    }


def check_for_updates():
    """Retorna True se houver atualização disponível, False caso contrário."""
    info = get_update_info()
    return bool(info and info.get("available"))


def auto_update():
    """
    Executa git pull --ff-only origin main no diretório do script.
    Retorna:
        True  -> pull bem-sucedido
        False -> falha no pull
    """
    script_dir = _script_dir()
    try:
        result = subprocess.run(
            ["git", "pull", "--ff-only", "origin", "main"],
            cwd=script_dir,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if result.returncode == 0:
            out = (result.stdout or "").strip()
            if out:
                print(out)
            return True
        err = (result.stderr or result.stdout or "").strip()
        if err:
            print(f"  [AVISO] git pull falhou: {err}")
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
