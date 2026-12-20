import os
import sys
import io
import json
import time
import shutil
import signal
import subprocess
import importlib
import contextlib

from lamensync_core.tui.terminal import Terminal
from lamensync_core.tui.renderer import Renderer, truncate_text
from lamensync_core.config import CONFIG_FILE, SESSION_NAME, get_api_credentials
from lamensync_core.chat_ids import normalize_chat_id
from lamensync_core.updater import get_update_info, auto_update, restart_script, get_current_version
from lamensync_core import bootstrap


class ProgressSink:
    """Recebe eventos do progress_renderer e desenha na TUI."""

    def __init__(self, app):
        self.app = app
        self.progress_lines = []
        self.transfer_line = None

    def _poll(self):
        try:
            self.app.terminal.poll_cancel_key()
        except KeyboardInterrupt:
            raise

    def set_progress(self, scanned, total, cloned, ignored, errors, start_ts, status="", estimator=None):
        self._poll()
        from lamensync_core.time_estimator import format_hms
        elapsed = max(1e-6, time.time() - start_ts)
        rate = scanned / elapsed
        eta = None
        if estimator and scanned > 0 and total > scanned:
            eta = estimator.estimate_remaining(total - scanned)
        if eta is None and rate > 0 and total > scanned:
            eta = (total - scanned) / rate
        if scanned < 5:
            eta_str = "ETA calculando..."
        elif eta and eta > 0:
            eta_str = f"ETA {format_hms(eta)}"
        else:
            eta_str = "ETA --:--"
        pct = (scanned / total) if total else 0.0
        pct = max(0.0, min(1.0, pct))
        width, _ = self.app.terminal.get_size()
        bar_w = max(8, min(28, width - 32))
        filled = int(bar_w * pct)
        if self.app.terminal.unicode:
            bar = ("█" * filled) + ("░" * (bar_w - filled))
        else:
            bar = ("=" * filled) + ("-" * (bar_w - filled))
        lines = [
            f"[{bar}] {pct * 100:5.1f}%  {scanned}/{total}",
            f"{status}  •  C:{cloned} I:{ignored} E:{errors}  {rate:.1f} msg/s  {eta_str}",
        ]
        self.progress_lines = lines
        self.app.renderer.set_progress(lines, transfer=self.transfer_line)

    def log(self, text, color=None):
        self._poll()
        clean = str(text).strip()
        if not clean:
            return
        if color is not None:
            style = "yellow" if "WARNING" in str(color) else ("red" if "FAIL" in str(color) else None)
        else:
            low = clean.lower()
            if clean.startswith("[AVISO]") or clean.startswith("⚠"):
                style = "yellow"
            elif clean.startswith("[ERRO]") or clean.startswith("✖"):
                style = "red"
            else:
                style = None
        self.app.renderer.add_message(clean, style)

    def set_transfer(self, action_name, context, current, total, speed_mbps):
        self._poll()
        pct = (current / total * 100) if total else 0
        cur_mb = current / (1024 * 1024)
        tot_mb = total / (1024 * 1024)
        self.transfer_line = (
            f"{context} [{action_name}] {pct:.0f}%  "
            f"{cur_mb:.1f}/{tot_mb:.1f} MB @ {speed_mbps:.2f} Mbps"
        )
        self.app.renderer.set_progress(self.progress_lines, transfer=self.transfer_line)

    def end_progress(self):
        self.progress_lines = []
        self.transfer_line = None
        self.app.renderer.clear_progress()


class TuiApp:
    def __init__(self):
        self.terminal = Terminal()
        self.renderer = Renderer(self.terminal)
        self._prev_sigterm = None
        self._active = False

    def enter(self):
        self.terminal.enter()
        self._active = True
        try:
            self._prev_sigterm = signal.getsignal(signal.SIGTERM)
            signal.signal(signal.SIGTERM, self._handle_sigterm)
        except Exception:
            pass
        self.renderer.render(force=True)

    def leave(self):
        if not self._active:
            return
        try:
            if self._prev_sigterm is not None:
                signal.signal(signal.SIGTERM, self._prev_sigterm)
        except Exception:
            pass
        self.terminal.leave()
        self._active = False

    def _handle_sigterm(self, signum, frame):
        self.leave()
        raise SystemExit(143)

    def __enter__(self):
        self.enter()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.leave()
        return False

    def add(self, text, color=None):
        self.renderer.add_message(text, color)

    def set_status(self, text):
        self.renderer.set_status(text)

    def prompt_text(self, label, hint="", default="", mask=False, validator=None):
        text = default or ""
        special = {
            "up", "down", "left", "right", "enter", "backspace", "esc", "tab",
            "ctrl+c", "ctrl+u", "pageup", "pagedown", "home", "end", "delete",
            "unknown",
        }
        while True:
            self.renderer.set_prompt(
                label, text, mask=mask, hint=hint,
                footer="Enter confirmar • Backspace apagar • Ctrl+U limpar • Esc voltar"
            )
            key = self.terminal.read_key()
            if key is None:
                continue
            if key == "ctrl+c":
                self.renderer.clear_prompt()
                raise KeyboardInterrupt
            if key == "esc":
                self.renderer.clear_prompt()
                return None
            if key == "enter":
                if validator:
                    err = validator(text)
                    if err:
                        self.renderer.add_message(err, "yellow")
                        continue
                self.renderer.clear_prompt()
                return text
            if key == "backspace":
                text = text[:-1]
            elif key == "ctrl+u":
                text = ""
            elif key not in special and key and key.isprintable():
                if len(text) < 400:
                    text += key

    def select(self, title, options, default=0, footer=None):
        items = [{"text": opt, "checked": None} for opt in options]
        cursor = max(0, min(default, len(items) - 1)) if items else 0
        self.renderer.set_menu(title, items, cursor,
                               footer=footer or "Enter selecionar • ↑↓ navegar • Esc voltar")
        while True:
            key = self.terminal.read_key()
            if key is None:
                continue
            if key == "ctrl+c":
                self.renderer.clear_menu()
                raise KeyboardInterrupt
            if key == "esc":
                self.renderer.clear_menu()
                return None
            if key in ("up", "k"):
                cursor = (cursor - 1) % len(items)
            elif key in ("down", "j"):
                cursor = (cursor + 1) % len(items)
            elif key == "home":
                cursor = 0
            elif key == "end":
                cursor = len(items) - 1
            elif key == "enter" or key == "tab":
                self.renderer.clear_menu()
                return cursor
            elif key.isdigit() and 1 <= int(key) <= len(items):
                self.renderer.clear_menu()
                return int(key) - 1
            self.renderer.set_menu(title, items, cursor,
                                   footer=footer or "Enter selecionar • ↑↓ navegar • Esc voltar")

    def ask_yes_no(self, question, default_yes=True):
        choice = self.select(question, ["Sim", "Não"], default=0 if default_yes else 1,
                             footer="Enter selecionar • ↑↓ navegar • Esc cancelar")
        if choice is None:
            return False
        return choice == 0

    def multiselect(self, title, options, preselected=None):
        selected = set(preselected or [])
        items = [{"text": opt, "checked": i in selected} for i, opt in enumerate(options)]
        items.append({"text": "Continuar", "checked": None, "action": True, "suffix": ""})
        cursor = 0

        def sync():
            for i, opt in enumerate(options):
                items[i]["checked"] = i in selected
            n = len(selected)
            items[-1]["suffix"] = f"({n} selecionado(s))" if n else "(nenhum selecionado)"

        while True:
            sync()
            self.renderer.set_menu(
                title, items, cursor,
                footer="Espaço/Enter marcar • A todos • ↑↓ navegar • Esc voltar"
            )
            key = self.terminal.read_key()
            if key is None:
                continue
            if key == "ctrl+c":
                self.renderer.clear_menu()
                raise KeyboardInterrupt
            if key == "esc":
                self.renderer.clear_menu()
                return None
            if key in ("up", "k"):
                cursor = (cursor - 1) % len(items)
            elif key in ("down", "j"):
                cursor = (cursor + 1) % len(items)
            elif key == "home":
                cursor = 0
            elif key == "end":
                cursor = len(items) - 1
            elif key == "a":
                if len(selected) == len(options):
                    selected.clear()
                else:
                    selected = set(range(len(options)))
            elif key in ("enter", " "):
                if cursor < len(options):
                    if cursor in selected:
                        selected.remove(cursor)
                    else:
                        selected.add(cursor)
                else:
                    if selected:
                        self.renderer.clear_menu()
                        return sorted(selected)
                    self.renderer.add_message("Selecione ao menos uma opção antes de continuar.", "yellow")
                    cursor = 0


def _capture_output(app, fn):
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            result = fn()
    except Exception:
        out = buf.getvalue()
        for line in out.splitlines():
            if line.strip():
                app.add("  " + line.strip(), "dim")
        raise
    for line in buf.getvalue().splitlines():
        if line.strip():
            app.add("  " + line.strip(), "dim")
    return result


def _credentials_tui(app):
    api_id = os.getenv("TELEGRAM_API_ID")
    api_hash = os.getenv("TELEGRAM_API_HASH")
    if api_id and api_hash:
        app.add("✔ Credenciais carregadas das variáveis de ambiente.", "green")
        return int(api_id), api_hash

    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                creds = json.load(f)
            app.add("✔ Credenciais carregadas do config.json.", "green")
            return int(creds["api_id"]), creds["api_hash"]
        except Exception as e:
            app.add(f"⚠ Erro ao ler config.json: {e}", "yellow")

    app.add("Primeira configuração: informe suas credenciais do Telegram (my.telegram.org).", "cyan")

    def valid_id(v):
        if not v.strip().isdigit():
            return "API ID deve ser numérico."
        return None

    while True:
        api_id = app.prompt_text("Digite seu API ID", validator=valid_id)
        if api_id is None:
            return None, None
        api_hash = app.prompt_text("Digite seu API Hash")
        if api_hash is None:
            return None, None
        if api_id.strip() and api_hash.strip():
            break
        app.add("API ID e API Hash são obrigatórios.", "yellow")

    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump({"api_id": int(api_id), "api_hash": api_hash.strip()}, f)
        try:
            os.chmod(CONFIG_FILE, 0o600)
        except Exception:
            pass
        app.add("✔ Credenciais salvas em config.json.", "green")
    except Exception as e:
        app.add(f"⚠ Não foi possível salvar credenciais: {e}", "yellow")
    return int(api_id), api_hash.strip()


def _connect_tui(app, api_id, api_hash):
    from telethon.sync import TelegramClient
    from telethon.errors.rpcerrorlist import SessionPasswordNeededError

    app.add("Conectando ao Telegram...", "cyan")
    client = TelegramClient(SESSION_NAME, api_id, api_hash)
    client.connect()

    if not client.is_user_authorized():
        app.add("Login necessário. Envie o telefone, código e senha (se houver 2FA).", "cyan")
        while True:
            phone = app.prompt_text("Telefone (ex.: +5511999999999)")
            if phone is None:
                client.disconnect()
                return None
            phone = phone.strip()
            try:
                sent = client.send_code_request(phone)
                break
            except Exception as e:
                app.add(f"✖ Erro ao enviar código: {e}", "red")
        while True:
            code = app.prompt_text("Código recebido pelo Telegram")
            if code is None:
                client.disconnect()
                return None
            try:
                client.sign_in(phone=phone, code=code.strip(),
                               phone_code_hash=sent.phone_code_hash)
                break
            except SessionPasswordNeededError:
                pwd = app.prompt_text("Senha da verificação em duas etapas", mask=True)
                if pwd is None:
                    client.disconnect()
                    return None
                try:
                    client.sign_in(password=pwd)
                    break
                except Exception as e:
                    app.add(f"✖ Senha inválida: {e}", "red")
            except Exception as e:
                app.add(f"✖ Código inválido/expirado: {e}. Reenviando...", "red")
                try:
                    sent = client.send_code_request(phone)
                except Exception:
                    pass
    app.add("✔ Conectado ao Telegram.", "green")
    return client


def _origin_and_topics_tui(app, client):
    from telethon.tl.functions.channels import GetFullChannelRequest
    from lamensync_core.topic_selector import is_forum_chat, list_forum_topics
    from lamensync_core.menu_finder import get_topic_name

    while True:
        raw = app.prompt_text(
            "ID do chat de origem (com ou sem -100)",
            hint="Ex.: 2068756234 ou -1002068756234"
        )
        if raw is None:
            return None, None
        try:
            origin = normalize_chat_id(raw)
        except ValueError as e:
            app.add(f"✖ {e}", "red")
            continue
        try:
            full = client(GetFullChannelRequest(origin))
            title = getattr(full.chats[0], "title", None)
        except Exception as e:
            app.add(f"✖ Não foi possível acessar o chat {origin}: {e}", "red")
            continue
        forum = is_forum_chat(client, origin)
        app.add(f"✔ Chat: {title or origin} ({'fórum' if forum else 'canal/grupo'})", "green")
        if forum:
            app.add("Buscando tópicos...", "dim")
            topics = list_forum_topics(client, origin)
            if not topics:
                app.add("⚠ Não foi possível listar tópicos; será clonada a conversa inteira.", "yellow")
                return origin, []
            options = []
            for t in topics:
                tags = []
                if t.get("pinned"):
                    tags.append("fixado")
                if t.get("closed"):
                    tags.append("fechado")
                tag = f"  ({', '.join(tags)})" if tags else ""
                options.append(f"{t['id']:>9}  {t['title']}{tag}")
            idxs = app.multiselect(f"Selecione os tópicos de {title or origin}", options)
            if idxs is None:
                return None, None
            return origin, [topics[i] for i in idxs]
        app.add("Este chat não é um fórum; a conversa inteira será clonada.", "dim")
        return origin, []


def _content_tui(app):
    from lamensync_core.content_handler import ALL_CONTENT_TYPES, CONTENT_TYPE_LABELS
    labels = [CONTENT_TYPE_LABELS[t].capitalize() for t in ALL_CONTENT_TYPES]
    idxs = app.multiselect(
        "O que deseja clonar?",
        labels,
        preselected=list(range(len(ALL_CONTENT_TYPES))),
    )
    if idxs is None:
        return None
    return [ALL_CONTENT_TYPES[i] for i in idxs]


def _destination_tui(app, client, origin, entries):
    from telethon.tl.functions.channels import GetFullChannelRequest
    from lamensync_core.state_manager import get_destination_option
    from lamensync_core.content_handler import create_destination_channel
    from lamensync_core.forum_destination import create_destination_supergroup

    active = [e for e in entries if not e.get("skipped")]
    if len(active) == 1:
        entry = active[0]
        choice = app.select(
            "Canal de destino",
            ["Criar canal novo automaticamente (recomendado)", "Usar um canal existente"],
            default=0,
        )
        if choice is None:
            return None
        if choice == 0:
            res = _capture_output(
                app, lambda: create_destination_channel(client, origin, entry.get("id"))
            )
            entry["destination_chat"], entry["channel_name"], entry["channel_description"] = res
        else:
            while True:
                raw = app.prompt_text("ID do canal de destino (com ou sem -100)")
                if raw is None:
                    return None
                try:
                    dest_id = normalize_chat_id(raw)
                    client.get_input_entity(dest_id)
                    full = client(GetFullChannelRequest(dest_id))
                    name = full.chats[0].title
                    entry["destination_chat"] = dest_id
                    entry["destination_topic_id"] = None
                    entry["channel_name"] = name
                    entry["channel_description"] = "Canal existente"
                    app.add(f"✔ Usando canal existente: {name}", "green")
                    break
                except Exception as e:
                    app.add(f"✖ Erro ao acessar canal: {e}", "red")
        return "separate"

    choice = app.select(
        f"Destino para {len(active)} tópicos",
        [
            "Criar um supergrupo (fórum) com os tópicos dentro (recomendado)",
            "Criar um canal separado para cada tópico",
            "Configurar manualmente cada tópico",
        ],
        default=0,
    )
    if choice is None:
        return None
    if choice == 0:
        dest_id, name, desc = _capture_output(
            app, lambda: create_destination_supergroup(client, origin)
        )
        for entry in entries:
            entry["destination_chat"] = dest_id
            entry["channel_name"] = name
            entry["channel_description"] = desc
            entry["destination_topic_id"] = None
        app.add("Os tópicos serão criados dentro do supergrupo, um por vez.", "dim")
        return "forum"
    if choice == 1:
        app.add("Os canais serão criados automaticamente, um por tópico.", "dim")
        return "separate"

    # Manual por tópico
    for idx, entry in enumerate(entries, start=1):
        label = entry.get("title") or "Conversa inteira"
        opt = app.select(
            f"[{idx}/{len(entries)}] {label}",
            ["Criar novo canal automaticamente", "Usar canal existente", "Pular este tópico"],
            default=0,
        )
        if opt is None:
            return None
        if opt == 1:
            while True:
                raw = app.prompt_text(f"ID do canal para '{label}' (com ou sem -100)")
                if raw is None:
                    return None
                try:
                    dest_id = normalize_chat_id(raw)
                    client.get_input_entity(dest_id)
                    full = client(GetFullChannelRequest(dest_id))
                    name = full.chats[0].title
                    entry["destination_chat"] = dest_id
                    entry["destination_topic_id"] = None
                    entry["channel_name"] = name
                    entry["channel_description"] = "Canal existente"
                    app.add(f"✔ Usando canal existente: {name}", "green")
                    break
                except Exception as e:
                    app.add(f"✖ Erro ao acessar canal: {e}", "red")
        elif opt == 2:
            entry["skipped"] = True
            entry["done"] = True
            app.add(f"Tópico pulado: {label}", "yellow")
    return "separate"


def _summary_lines(state):
    lines = []
    lines.append(f"Origem: {state['origin_chat']}")
    lines.append(f"Tópicos: {len(state['topics'])}")
    for t in state["topics"]:
        if t.get("skipped"):
            status = "pulado"
        elif t.get("done"):
            status = "concluído"
        else:
            status = "pendente"
        label = t.get("title") or "Conversa inteira"
        lines.append(f"  • {label} ({t.get('id')}) — {status}")
    return lines


def _clone_state_tui(app, client, state, lm):
    from lamensync_core.state_manager import save_resume_state, delete_resume_state, normalize_state
    from lamensync_core.cloner import clean_temp_dir
    from lamensync_core.client_manager import is_content_protected

    state = normalize_state(state)
    origin_chat = state["origin_chat"]
    content_types = state.get("content_types") or [
        "text", "photo", "video", "audio", "document", "sticker"
    ]
    content_protected = is_content_protected(client, origin_chat)
    should_download = content_protected
    if should_download:
        app.add("Modo download ativado (canal com proteção de conteúdo).", "dim")

    topics_state = state["topics"]
    total_topics = len(topics_state)
    sink = ProgressSink(app)
    from lamensync_core.progress_renderer import set_ui_sink
    set_ui_sink(sink)
    try:
        for topic_index, topic_entry in enumerate(topics_state):
            if topic_entry.get("done") or topic_entry.get("skipped"):
                continue
            state["current_topic_index"] = topic_index
            label = topic_entry.get("title") or (
                "Conversa inteira" if topic_entry.get("id") is None
                else f"Tópico {topic_entry.get('id')}"
            )
            app.add(f"▸ [{topic_index + 1}/{total_topics}] Clonando: {label}", "cyan")

            destination_chat = _capture_output(
                app,
                lambda e=topic_entry: lm._ensure_topic_destination(
                    client, origin_chat, e, interactive=False
                )
            )
            if destination_chat is None:
                state["last_run"] = __import__("datetime").datetime.now().isoformat()
                save_resume_state(state)
                continue

            if state.get("destination_mode") == "forum":
                ok = _capture_output(
                    app,
                    lambda e=topic_entry: lm._ensure_destination_topic(
                        client, destination_chat, e, interactive=False
                    )
                )
                if not ok:
                    state["last_run"] = __import__("datetime").datetime.now().isoformat()
                    save_resume_state(state)
                    continue
                state["last_run"] = __import__("datetime").datetime.now().isoformat()
                save_resume_state(state)

            destination_entity = lm._get_destination_entity(client, destination_chat)
            if destination_entity is None:
                app.add("✖ Não foi possível obter o canal de destino.", "red")
                raise SystemExit(1)

            if topic_entry.get("channel_name"):
                app.add(f"Canal de destino: {topic_entry['channel_name']} ({destination_chat})", "dim")

            status_text = f"[{topic_index + 1}/{total_topics}] {label}"
            lm._clone_topic(
                client, origin_chat, destination_chat, destination_entity,
                topic_entry, content_types, should_download,
                state, topic_index, status_text
            )
            topic_entry["done"] = True
            state["last_run"] = __import__("datetime").datetime.now().isoformat()
            save_resume_state(state)
            app.add(f"✔ Tópico concluído: {label}", "green")
    finally:
        set_ui_sink(None)

    if all(t.get("done") or t.get("skipped") for t in topics_state):
        clean_temp_dir()
        delete_resume_state()
    return state


def _flow_tui(app):
    summary_out = []

    # --- Verificação de atualizações ---
    app.set_status("verificando atualizações...")
    info = get_update_info()
    app.set_status("")
    if info and info.get("available"):
        app.add("Nova versão disponível no GitHub!", "yellow")
        local_line = f"Versão atual: {info.get('local_version') or get_current_version()}"
        if info.get("local_commit"):
            local_line += f" ({info['local_commit']})"
        remote_line = f"Nova versão: {info.get('remote_version') or 'disponível'}"
        if info.get("remote_commit"):
            remote_line += f" ({info['remote_commit']})"
        app.add(local_line)
        app.add(remote_line)
        if info.get("summary"):
            app.add(f"Novidade: {info['summary']}", "dim")
        if app.ask_yes_no("Deseja atualizar agora?", default_yes=True):
            app.leave()
            print("Atualizando...")
            if auto_update():
                restart_script()
                return ["restart"]
            print("Não foi possível atualizar automaticamente. Continuando com a versão atual.")
            app.enter()

    # --- ffmpeg ---
    if not shutil.which("ffmpeg"):
        installed = False
        if bootstrap.is_termux() and shutil.which("pkg"):
            if app.ask_yes_no("ffmpeg não encontrado. Instalar agora com pkg?", default_yes=True):
                app.leave()
                try:
                    subprocess.run(["pkg", "install", "-y", "ffmpeg"], timeout=600)
                except Exception as e:
                    print(f"Falha ao instalar ffmpeg: {e}")
                app.enter()
                installed = bool(shutil.which("ffmpeg"))
        if not installed and not shutil.which("ffmpeg"):
            app.add("⚠ ffmpeg não encontrado: miniaturas de vídeo não serão geradas.", "yellow")

    api_id, api_hash = _credentials_tui(app)
    if not api_id:
        return []

    client = _connect_tui(app, api_id, api_hash)
    if client is None:
        return []

    import lamensync as lm
    from lamensync_core import state_manager as sm
    from lamensync_core.client_manager import is_content_protected

    try:
        while True:
            saved_state = sm.load_resume_state()
            if saved_state:
                saved_state = sm.normalize_state(saved_state) or saved_state
            resuming = False
            if saved_state:
                app.add("Encontrei uma clonagem salva:", "cyan")
                for line in _state_summary_lines(saved_state):
                    app.add("  " + line, "dim")
                choice = app.select(
                    "O que deseja fazer?",
                    ["Retomar clonagem salva (recomendado)", "Começar uma nova clonagem"],
                    default=0,
                )
                if choice is None:
                    return summary_out
                if choice == 0:
                    resuming = True
                else:
                    _capture_output(app, sm.delete_resume_state)

            if resuming:
                state = sm.normalize_state(saved_state)
                origin_chat = state["origin_chat"]
                app.add(f"Retomando clonagem do chat {origin_chat}...", "cyan")
            else:
                origin_chat, selected_topics = _origin_and_topics_tui(app, client)
                if origin_chat is None:
                    return summary_out
                if selected_topics:
                    topics_state = [sm.make_topic_entry(t) for t in selected_topics]
                else:
                    topics_state = [sm.make_topic_entry({"id": None, "title": None})]

                content_types = _content_tui(app)
                if content_types is None:
                    return summary_out

                mode = _destination_tui(app, client, origin_chat, topics_state)
                if mode is None:
                    return summary_out
                if all(t.get("skipped") for t in topics_state):
                    app.add("Nenhum tópico selecionado para clonar.", "yellow")
                    return summary_out

                content_protected = _capture_output(
                    app, lambda: is_content_protected(client, origin_chat)
                )
                if content_protected:
                    app.add("⚠ Este chat tem proteção de conteúdo ativada!", "yellow")
                    app.add("O script tentará baixar e reenviar as mídias (mais lento).", "dim")
                    if not app.ask_yes_no("Deseja continuar mesmo assim?", default_yes=True):
                        app.add("Operação cancelada.", "yellow")
                        return summary_out

                state = {
                    "origin_chat": origin_chat,
                    "topics": topics_state,
                    "current_topic_index": 0,
                    "destination_mode": mode,
                    "content_types": content_types,
                    "last_run": __import__("datetime").datetime.now().isoformat(),
                }

                app.add("──────────── Resumo ────────────", "dim")
                app.add(f"Origem: {origin_chat}")
                for t in topics_state:
                    app.add(f"  • {t.get('title') or 'Conversa inteira'} ({t.get('id')})")
                app.add(f"Destino: {'supergrupo (fórum)' if mode == 'forum' else 'canal(is) separado(s)'}")
                app.add(f"Conteúdo: {', '.join(content_types)}")
                app.add("────────────────────────────────", "dim")
                if not app.ask_yes_no("Iniciar clonagem?", default_yes=True):
                    app.add("Operação cancelada.", "yellow")
                    return summary_out
                _capture_output(app, lambda: sm.save_resume_state(state))

            try:
                state = _clone_state_tui(app, client, state, lm)
            except KeyboardInterrupt:
                app.add("\n⏸ Interrompido. Progresso salvo para retomar depois.", "yellow")
                return summary_out

            topics_state = state["topics"]
            totals = {"scanned": 0, "cloned": 0, "ignored": 0, "errors": 0}
            for t in topics_state:
                for k in totals:
                    totals[k] += t.get(k, 0) or 0
            app.add("✔ Clonagem concluída!", "green")
            summary = [
                "Clonagem concluída!",
                f"Processadas: {totals['scanned']} | Clonadas: {totals['cloned']} | "
                f"Ignoradas: {totals['ignored']} | Erros: {totals['errors']}",
            ]
            for t in topics_state:
                summary.append(
                    f"  • {t.get('title') or 'Conversa inteira'}: "
                    f"C:{t.get('cloned',0)} I:{t.get('ignored',0)} E:{t.get('errors',0)}"
                )
            summary_out = summary
            for line in summary[1:]:
                app.add(line, "dim")

            choice = app.select(
                "O que deseja fazer agora?",
                ["Clonar outro canal", "Sair"],
                default=1,
            )
            if choice is None or choice == 1:
                return summary_out
    finally:
        try:
            client.disconnect()
        except Exception:
            pass


def _state_summary_lines(state):
    lines = [
        f"Canal de origem: {state.get('origin_chat', '?')}",
        f"Destino: {state.get('destination_chat') or 'a definir'}",
        f"Data: {state.get('last_run', '?')}",
        "Tópicos:",
    ]
    for i, entry in enumerate(state.get("topics") or [], start=1):
        label = entry.get("title") or "Conversa inteira"
        status = "concluído" if entry.get("done") else ("pulado" if entry.get("skipped") else "pendente/andamento")
        lines.append(f"  {i}. {label} (ID {entry.get('id')}) — {status} | "
                     f"C:{entry.get('cloned',0)} I:{entry.get('ignored',0)} E:{entry.get('errors',0)}")
    return lines


def run_plain(app_main=None):
    from lamensync_core.supervisor import supervised_main
    if app_main is None:
        import lamensync as lm
        app_main = lm.main
    supervised_main(lambda: app_main(None))


def run_app(app_main=None):
    """Ponto de entrada principal: TUI interativa com fallback para modo texto."""
    if (os.getenv("LAMENSYNC_PLAIN") == "1"
            or os.getenv("LAMENSYNC_AUTO_RESUME") == "1"
            or not (sys.stdin.isatty() and sys.stdout.isatty())):
        return run_plain(app_main)

    app = TuiApp()
    if not app.terminal.ansi:
        return run_plain(app_main)

    summary = []
    interrupted = False
    try:
        with app:
            app.add("Olá! Vou te ajudar a clonar canais e fóruns do Telegram.", "cyan")
            app.add("Use as setas para navegar, Enter para confirmar e Esc para voltar.", "dim")
            summary = _flow_tui(app) or []
    except KeyboardInterrupt:
        summary = []
        interrupted = True
    except Exception as e:
        app.leave()
        print(f"✖ Erro inesperado na interface: {e}")
        import logging
        logging.error(f"Erro na TUI: {e}")
        return

    if summary:
        print()
        for line in summary:
            print(line)
    elif interrupted:
        print("\nInterrompido.")
