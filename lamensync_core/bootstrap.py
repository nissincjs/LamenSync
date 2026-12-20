import os
import sys
import subprocess
import hashlib
import importlib.metadata
import importlib.util

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REQUIREMENTS_FILE = os.path.join(BASE_DIR, "requirements.txt")
VENV_DIR = os.path.join(BASE_DIR, ".venv")
DEPS_MARKER = os.path.join(VENV_DIR, ".deps_hash")

MODULE_ALIASES = {
    "telethon": "telethon",
    "colorama": "colorama",
    "tqdm": "tqdm",
}


def is_termux():
    prefix = os.environ.get("PREFIX", "")
    return (
        "com.termux" in prefix
        or "com.termux" in os.environ.get("HOME", "")
        or bool(os.environ.get("TERMUX_VERSION"))
    )


def _venv_python_path():
    if os.name == "nt":
        return os.path.join(VENV_DIR, "Scripts", "python.exe")
    return os.path.join(VENV_DIR, "bin", "python")


def _parse_requirements():
    reqs = []
    if not os.path.exists(REQUIREMENTS_FILE):
        return reqs
    with open(REQUIREMENTS_FILE, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            if "==" in line:
                name, version = line.split("==", 1)
                reqs.append((name.strip(), version.strip(), line))
            else:
                reqs.append((line, None, line))
    return reqs


def _requirement_satisfied(name, version):
    try:
        installed = importlib.metadata.version(name)
        if version is None or installed == version:
            return True
    except Exception:
        pass

    if version is None:
        module = name.lower().replace("-", "_")
        module = MODULE_ALIASES.get(module, module)
        try:
            return importlib.util.find_spec(module) is not None
        except Exception:
            return False
    return False


def get_missing_requirements():
    return [
        req for req in _parse_requirements()
        if not _requirement_satisfied(req[0], req[1])
    ]


def _requirements_hash():
    try:
        with open(REQUIREMENTS_FILE, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except Exception:
        return ""


def _venv_marker_ok():
    try:
        with open(DEPS_MARKER, "r", encoding="utf-8") as f:
            return f.read().strip() == _requirements_hash()
    except Exception:
        return False


def _write_venv_marker():
    try:
        with open(DEPS_MARKER, "w", encoding="utf-8") as f:
            f.write(_requirements_hash())
    except Exception:
        pass


def _pip_available(python_exe):
    try:
        res = subprocess.run(
            [python_exe, "-m", "pip", "--version"],
            capture_output=True, text=True, timeout=30
        )
        return res.returncode == 0
    except Exception:
        return False


def _pip_install(python_exe, extra_args=None):
    if not _pip_available(python_exe):
        try:
            subprocess.run(
                [python_exe, "-m", "ensurepip", "--upgrade"],
                capture_output=True, text=True, timeout=120
            )
        except Exception:
            pass
        if not _pip_available(python_exe):
            return False, "pip não está disponível neste Python."

    cmd = [python_exe, "-m", "pip", "install", "--disable-pip-version-check", "-q"]
    if extra_args:
        cmd.extend(extra_args)
    cmd.extend(["-r", REQUIREMENTS_FILE])

    verbose = os.getenv("LAMENSYNC_VERBOSE", "0") == "1"
    print("⚙ Preparando ambiente (instalando dependências)...", flush=True)
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        return False, "tempo limite excedido ao instalar dependências."
    except Exception as e:
        return False, str(e)

    if res.returncode == 0:
        print("✔ Dependências instaladas.", flush=True)
        return True, ""
    err = (res.stderr or res.stdout or "").strip()
    if verbose and err:
        print(err)
    return False, err


def _reexec(python_exe):
    script_path = os.path.abspath(sys.argv[0])
    args = [python_exe, script_path] + sys.argv[1:]
    env = os.environ.copy()
    env["LAMENSYNC_BOOTSTRAP_DONE"] = "1"
    if os.name == "nt":
        sys.exit(subprocess.run(args, env=env).returncode)
    os.execve(python_exe, args, env)


def _show_missing_error(missing):
    print("\n✖ Não foi possível instalar automaticamente as dependências faltantes:")
    for name, version, _ in missing:
        suffix = f"=={version}" if version else ""
        print(f"   - {name}{suffix}")
    print("\nInstale manualmente:")
    if is_termux():
        print("   pkg install python python-pip git")
        print(f"   python -m pip install -r {REQUIREMENTS_FILE}")
    else:
        print(f"   python3 -m pip install -r {REQUIREMENTS_FILE}")
        print("   (em sistemas Debian/Ubuntu pode ser necessário: sudo apt install python3-venv python3-pip)")
    print()


def ensure_environment():
    """Garante que as dependências do requirements.txt estejam instaladas.

    - Se já estiverem todas presentes: retorna imediatamente (sem rede).
    - Tenta usar .venv; se falhar (ex.: Termux), instala no Python atual (--user).
    - Reexecuta o script no interpretador correto preservando os argumentos.
    """
    requirements = _parse_requirements()
    if not requirements:
        return
    missing = get_missing_requirements()
    if not missing:
        return

    if os.environ.get("LAMENSYNC_BOOTSTRAP_DONE") == "1":
        _show_missing_error(missing)
        sys.exit(1)
    os.environ["LAMENSYNC_BOOTSTRAP_DONE"] = "1"

    venv_python = _venv_python_path()
    in_project_venv = (
        os.path.realpath(sys.prefix) == os.path.realpath(VENV_DIR)
        or (os.path.exists(venv_python)
            and os.path.abspath(sys.executable) == os.path.abspath(venv_python))
    )

    if in_project_venv:
        ok, err = _pip_install(sys.executable)
        if ok:
            _reexec(sys.executable)
            return
        print(f"✖ Falha ao instalar dependências: {err}")
        _show_missing_error(missing)
        sys.exit(1)

    # Tenta criar/usar .venv local
    if not os.path.exists(venv_python):
        try:
            print("⚙ Preparando ambiente (criando .venv)...", flush=True)
            res = subprocess.run(
                [sys.executable, "-m", "venv", VENV_DIR],
                capture_output=True, text=True, timeout=180
            )
            if res.returncode != 0:
                err = (res.stderr or res.stdout or "").strip()
                if err:
                    print(f"  [aviso] .venv indisponível: {err.splitlines()[-1]}")
        except Exception as e:
            print(f"  [aviso] .venv indisponível: {e}")

    if os.path.exists(venv_python):
        if _venv_marker_ok():
            _reexec(venv_python)
            return
        ok, err = _pip_install(venv_python)
        if ok:
            _write_venv_marker()
            _reexec(venv_python)
            return
        print(f"  [aviso] Falha ao instalar no .venv: {err}")
        print("  Tentando instalar no Python atual...")

    # Fallback universal: pip --user no interpretador atual
    extra = ["--user"]
    if is_termux():
        extra = []
    ok, err = _pip_install(sys.executable, extra_args=extra)
    if not ok and err and "externally-managed-environment" in err:
        ok, err = _pip_install(
            sys.executable,
            extra_args=extra + ["--break-system-packages"]
        )
    if ok:
        _reexec(sys.executable)
        return

    # Pode ter sido instalado mas o processo atual ainda nao enxerga
    if not get_missing_requirements():
        _reexec(sys.executable)
        return

    _show_missing_error(missing)
    sys.exit(1)


def maybe_install_ffmpeg(assume_yes=False):
    """Instala ffmpeg pelo pkg no Termux (se o usuario aceitar)."""
    import shutil
    if shutil.which("ffmpeg"):
        return True
    if not (is_termux() and shutil.which("pkg")):
        return False
    answer = "s" if assume_yes else None
    if answer is None:
        if not sys.stdin.isatty():
            return False
        try:
            raw = input("ffmpeg não encontrado. Instalar agora com 'pkg install ffmpeg'? (s/n) [s]: ").strip().lower()
            answer = raw or "s"
        except Exception:
            return False
    if answer in ("s", "sim", "y", "yes"):
        print("⚙ Instalando ffmpeg via pkg...", flush=True)
        try:
            res = subprocess.run(["pkg", "install", "-y", "ffmpeg"], timeout=600)
            return res.returncode == 0 and bool(shutil.which("ffmpeg"))
        except Exception as e:
            print(f"  [aviso] Falha ao instalar ffmpeg: {e}")
    return False
