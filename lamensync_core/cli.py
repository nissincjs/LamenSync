import os
import sys
import shutil
import platform
import argparse
import importlib.metadata

from lamensync_core.chat_ids import normalize_chat_id
from lamensync_core.config import BASE_DIR, SESSION_NAME, CONFIG_FILE
from lamensync_core import bootstrap
from lamensync_core.updater import get_current_version, get_update_info, get_remote_version, auto_update
from lamensync_core.ui_helpers import Colors, color_print, color_supported, ask_yes_no


def _parse_topics(value):
    if value is None:
        return None
    low = value.strip().lower()
    if low in ("all", "todos", "tudo", "*"):
        return "all"
    result = []
    for part in value.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            tid = int(part)
        except ValueError:
            raise ValueError(f"ID de tópico inválido: {part}")
        if tid <= 0:
            raise ValueError(f"ID de tópico inválido: {part}")
        result.append(tid)
    if not result:
        raise ValueError("informe ao menos um tópico (ex.: 1,5,12) ou 'all'")
    return result


def _parse_destination(value):
    if value is None:
        return None
    low = value.strip().lower()
    if low in ("new", "novo", "nova", "auto"):
        return "new"
    return normalize_chat_id(value)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="lamensync",
        description="LamenSync — clonagem de canais e fóruns do Telegram.",
        epilog=(
            "Exemplos:\n"
            "  lamensync\n"
            "  lamensync clone --origin 2068756234 --topics all --content all --yes\n"
            "  lamensync clone -o -1002068756234 -t 151368,171408 -d new --mode forum -y\n"
            "  lamensync resume --yes\n"
            "  lamensync topics --origin 2068756234 --search jogos\n"
            "  lamensync update --check\n"
            "  lamensync doctor\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--version", action="version",
        version=f"LamenSync {get_current_version()}",
    )

    sub = parser.add_subparsers(dest="command", metavar="comando")

    p_clone = sub.add_parser("clone", help="Inicia uma clonagem (pergunta só o que faltar)")
    p_clone.add_argument("-o", "--origin", help="ID do chat de origem (com ou sem -100)")
    p_clone.add_argument("-t", "--topics", help="IDs de tópicos separados por vírgula, ou 'all'")
    p_clone.add_argument("-c", "--content", help="Conteúdo: all, text,photo,video,audio,document,sticker (ou 1-7)")
    p_clone.add_argument("-d", "--destination", help="'new' para criar automaticamente ou ID de canal existente")
    p_clone.add_argument(
        "--mode", choices=["forum", "channels", "manual"],
        help="Para vários tópicos: supergrupo (forum), canais separados (channels) ou manual"
    )
    p_clone.add_argument("-y", "--yes", action="store_true", help="Aceita os padrões recomendados sem perguntar")
    p_clone.add_argument("--no-update", action="store_true", help="Não verifica/atualiza ao iniciar")
    p_clone.add_argument("--verbose", action="store_true", help="Saída detalhada")

    p_resume = sub.add_parser("resume", help="Retoma a última clonagem salva")
    p_resume.add_argument("-y", "--yes", action="store_true", help="Retoma sem perguntar")
    p_resume.add_argument("--no-update", action="store_true", help="Não verifica/atualiza ao iniciar")
    p_resume.add_argument("--verbose", action="store_true", help="Saída detalhada")

    p_topics = sub.add_parser("topics", help="Lista os tópicos de um fórum")
    p_topics.add_argument("-o", "--origin", required=True, help="ID do fórum (com ou sem -100)")
    p_topics.add_argument("--search", help="Filtra tópicos pelo título")

    p_update = sub.add_parser("update", help="Verifica e aplica atualizações do GitHub")
    p_update.add_argument("--check", action="store_true", help="Apenas verifica, sem atualizar")
    p_update.add_argument("-y", "--yes", action="store_true", help="Atualiza sem perguntar")

    sub.add_parser("doctor", help="Diagnóstico do ambiente, dependências e configuração")

    return parser


def _run_app(opts, app_main):
    from lamensync_core.supervisor import supervised_main
    if app_main is None:
        import lamensync as lamensync_module
        app_main = lamensync_module.main
    supervised_main(lambda: app_main(opts))


def _create_client():
    from telethon.sync import TelegramClient
    from lamensync_core.config import get_api_credentials
    api_id, api_hash = get_api_credentials()
    client = TelegramClient(SESSION_NAME, api_id, api_hash)
    client.start()
    return client


def _cmd_topics(args):
    from lamensync_core.topic_selector import list_forum_topics

    try:
        origin = normalize_chat_id(args.origin)
    except ValueError as e:
        print(f"✖ {e}")
        return 1

    client = None
    try:
        client = _create_client()
        topics = list_forum_topics(client, origin)
        if args.search:
            needle = args.search.lower()
            topics = [
                t for t in topics
                if needle in (t.get("title") or "").lower() or needle in str(t.get("id"))
            ]
        if not topics:
            print("Nenhum tópico encontrado (o chat pode não ser um fórum).")
            return 0

        title_w = min(50, max(10, max(len(t["title"]) for t in topics) + 2))
        print(f"\nTópicos de {origin} ({len(topics)}):")
        print(f"  {'ID':>10}  {'TÍTULO':<{title_w}}  STATUS")
        print(f"  {'-' * 10}  {'-' * title_w}  {'-' * 16}")
        for t in topics:
            tags = []
            if t.get("pinned"):
                tags.append("fixado")
            if t.get("closed"):
                tags.append("fechado")
            status = ", ".join(tags)
            title = t["title"]
            if len(title) > title_w:
                title = title[:title_w - 1] + "…"
            print(f"  {t['id']:>10}  {title:<{title_w}}  {status}")
        print()
        return 0
    except KeyboardInterrupt:
        print("\nInterrompido.")
        return 130
    except Exception as e:
        print(f"✖ Erro ao listar tópicos: {e}")
        return 1
    finally:
        if client is not None:
            try:
                client.disconnect()
            except Exception:
                pass


def _cmd_update(args):
    print("Verificando atualizações...")
    info = get_update_info()
    if info is None:
        print("Não foi possível verificar atualizações (sem acesso ao GitHub/git).")
        return 1
    if not info.get("available"):
        print(f"Você está na versão mais recente ({info.get('local_version')}).")
        return 0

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

    if args.check:
        return 0

    if not args.yes:
        if ask_yes_no("Deseja atualizar agora?", default="s") != "s":
            print("Atualização cancelada.")
            return 0

    if auto_update():
        print("✔ Atualização aplicada. Execute o LamenSync novamente para usar a nova versão.")
        return 0
    print("✖ Não foi possível atualizar automaticamente.")
    return 1


def _cmd_doctor(args):
    from lamensync_core.ui_helpers import get_term_cols  # noqa: F401 (import check)

    fails = []

    def line(ok, label, detail="", required=True):
        if ok:
            symbol, color = "✔", Colors.GREEN
        elif required:
            symbol, color = "✖", Colors.FAIL
            fails.append(label)
        else:
            symbol, color = "⚠", Colors.WARNING
        text = f"{symbol} {label}"
        if detail:
            text += f": {detail}"
        color_print(text, color)

    py_ver = ".".join(str(x) for x in sys.version_info[:3])
    line(sys.version_info >= (3, 8), "Python", py_ver)

    termux = bootstrap.is_termux()
    line(True, "Sistema", f"{platform.system()} {platform.machine()}" + (" (Termux)" if termux else ""))

    writable = os.access(BASE_DIR, os.W_OK)
    line(writable, "Diretório do projeto gravável", BASE_DIR)

    missing = bootstrap.get_missing_requirements()
    reqs = bootstrap._parse_requirements()
    installed_parts = []
    for name, version, _ in reqs:
        try:
            installed_parts.append(f"{name} {importlib.metadata.version(name)}")
        except Exception:
            installed_parts.append(f"{name} (faltando)")
    if missing:
        line(False, "Dependências Python", "faltando: " + ", ".join(r[0] for r in missing))
    else:
        line(True, "Dependências Python", ", ".join(installed_parts) or "nenhuma")

    git = shutil.which("git")
    if git:
        import subprocess
        try:
            gv = subprocess.run([git, "--version"], capture_output=True, text=True, timeout=5).stdout.strip()
        except Exception:
            gv = git
        line(True, "Git", gv)
    else:
        line(False, "Git", "não encontrado (atualização automática indisponível)", required=False)

    ffmpeg = shutil.which("ffmpeg")
    line(bool(ffmpeg), "ffmpeg", ffmpeg or "ausente (miniaturas de vídeo não serão geradas)", required=False)

    line(os.path.exists(CONFIG_FILE), "config.json", "presente" if os.path.exists(CONFIG_FILE) else "ausente (será pedido ao conectar)")
    session_file = SESSION_NAME + ".session"
    line(os.path.exists(session_file), "Sessão do Telegram", "presente" if os.path.exists(session_file) else "ausente (login será pedido)")

    tty = sys.stdin.isatty() and sys.stdout.isatty()
    term = os.environ.get("TERM", "")
    line(tty, "Terminal interativo", f"TERM={term or '?'}, cores={'sim' if color_supported() else 'não'}", required=False)

    remote = get_remote_version()
    if remote:
        local = get_current_version()
        if remote == local:
            line(True, "GitHub", f"versão remota {remote}")
        else:
            line(True, "GitHub", f"versão remota {remote} (local {local})")
    else:
        line(False, "GitHub", "sem acesso ao version.txt remoto", required=False)

    print()
    if fails:
        print(f"✖ {len(fails)} problema(s) obrigatório(s): {', '.join(fails)}")
        if termux:
            print("  No Termux, instale com: pkg install python python-pip git")
        return 1
    print("✔ Ambiente pronto para uso.")
    return 0


def main(argv=None, app_main=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.command:
        _run_app(None, app_main)
        return

    if args.command == "clone":
        from lamensync_core.content_handler import parse_content_types

        try:
            origin = normalize_chat_id(args.origin) if args.origin else None
            topics = _parse_topics(args.topics)
            destination = _parse_destination(args.destination)
            content_types = parse_content_types(args.content) if args.content else None
        except ValueError as e:
            parser.error(str(e))

        if args.verbose:
            os.environ["LAMENSYNC_VERBOSE"] = "1"
        opts = {
            "command": "clone",
            "label": "clone",
            "origin": origin,
            "topics": topics,
            "content_types": content_types,
            "destination": destination,
            "destination_mode": args.mode,
            "yes": args.yes,
            "no_update": args.no_update,
        }
        _run_app(opts, app_main)
        return

    if args.command == "resume":
        if args.verbose:
            os.environ["LAMENSYNC_VERBOSE"] = "1"
        opts = {
            "command": "resume",
            "label": "resume",
            "resume_only": True,
            "yes": args.yes,
            "no_update": args.no_update,
        }
        _run_app(opts, app_main)
        return

    if args.command == "topics":
        raise SystemExit(_cmd_topics(args))
    if args.command == "update":
        raise SystemExit(_cmd_update(args))
    if args.command == "doctor":
        raise SystemExit(_cmd_doctor(args))
