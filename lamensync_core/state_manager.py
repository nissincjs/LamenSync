import os
import sys
import json
import logging
from datetime import datetime
from telethon.tl.functions.channels import GetFullChannelRequest

from lamensync_core.config import RESUME_FILE
from lamensync_core.ui_helpers import Colors, color_print, timed_input, ask_option
from lamensync_core.chat_ids import normalize_chat_id
from lamensync_core.content_handler import create_destination_channel


def make_topic_entry(topic):
    """Cria a estrutura de estado de um topico (ou da conversa inteira quando id=None)."""
    tid = topic.get("id")
    title = topic.get("title")
    return {
        "id": tid,
        "title": title,
        "closed": bool(topic.get("closed", False)),
        "destination_chat": None,
        "destination_topic_id": None,
        "channel_name": None,
        "channel_description": None,
        "last_id": 0,
        "scanned": 0,
        "cloned": 0,
        "ignored": 0,
        "errors": 0,
        "menu_found": False,
        "done": False,
        "skipped": False,
    }


def normalize_state(state):
    """Migra estado antigo (topic_id unico) para o formato multi-topico."""
    if not isinstance(state, dict):
        return None

    if not isinstance(state.get("topics"), list):
        if "destination_chat" not in state:
            return None
        tid = state.get("topic_id")
        entry = make_topic_entry({
            "id": tid,
            "title": f"Tópico {tid}" if tid else None,
        })
        entry.update({
            "destination_chat": state.get("destination_chat"),
            "channel_name": state.get("channel_name", "Canal desconhecido"),
            "channel_description": state.get("channel_description", "Descrição não disponível"),
            "last_id": state.get("last_id", 0),
            "scanned": state.get("scanned", 0),
            "cloned": state.get("cloned", 0),
            "ignored": state.get("ignored", 0),
            "errors": state.get("errors", 0),
            "menu_found": state.get("menu_found", False),
            "done": False,
            "skipped": False,
        })
        state["topics"] = [entry]
        state["current_topic_index"] = 0

    defaults = make_topic_entry({"id": None, "title": None})
    for entry in state["topics"]:
        if not isinstance(entry, dict):
            return None
        for key, value in defaults.items():
            entry.setdefault(key, value)

    state.setdefault("current_topic_index", 0)
    state.setdefault("destination_mode", "separate")
    if state["current_topic_index"] is None or state["current_topic_index"] >= len(state["topics"]):
        state["current_topic_index"] = 0
    return state


def save_resume_state(state):
    """Salva o estado atual da clonagem para retomada posterior - SEM MENSAGEM NA TELA"""
    try:
        with open(RESUME_FILE, "w", encoding="utf-8") as file:
            json.dump(state, file, indent=2, ensure_ascii=False)
    except Exception as e:
        logging.error(f"Erro ao salvar estado: {e}")


def load_resume_state():
    """Carrega o estado salvo da clonagem"""
    if not os.path.exists(RESUME_FILE):
        return None

    try:
        with open(RESUME_FILE, "r", encoding="utf-8") as file:
            state = json.load(file)

        if not isinstance(state, dict) or "origin_chat" not in state:
            print("Estado inválido: chave 'origin_chat' ausente.")
            return None

        if "topics" not in state:
            required_keys = ['destination_chat', 'last_id', 'scanned', 'cloned', 'ignored', 'errors']
            for key in required_keys:
                if key not in state:
                    print(f"Estado inválido: chave '{key}' ausente.")
                    return None
        else:
            if not state["topics"]:
                print("Estado inválido: nenhum tópico salvo.")
                return None

        state = normalize_state(state)
        if state is None:
            print("Estado inválido: estrutura não reconhecida.")
            return None
        return state
    except json.JSONDecodeError:
        print("Erro: Arquivo de estado corrompido ou inválido.")
        return None
    except Exception as e:
        logging.error(f"Erro ao carregar estado: {e}")
        return None


def delete_resume_state():
    """Exclui o arquivo de estado"""
    try:
        if os.path.exists(RESUME_FILE):
            os.remove(RESUME_FILE)
            print("Arquivo de estado excluído.")
    except Exception as e:
        logging.error(f"Erro ao excluir arquivo de estado: {e}")


def display_resume_state(state):
    """Exibe informações sobre o estado salvo"""
    state = normalize_state(state) or state
    color_print("\n=== ESTADO SALVO ENCONTRADO ===", Colors.CYAN)
    print(f"Canal de origem: {state.get('origin_chat', 'Desconhecido')}")
    print(f"Data da última execução: {state.get('last_run', 'Desconhecida')}")
    content_types = state.get('content_types')
    if content_types:
        print(f"Tipos de conteúdo: {', '.join(content_types)}")
    if state.get('destination_mode') == 'forum':
        print("Destino: supergrupo com tópicos (fórum)")
    topics = state.get('topics') or []
    print(f"Tópicos ({len(topics)}):")
    for i, entry in enumerate(topics, start=1):
        label = entry.get('title') or "Conversa inteira"
        tid = entry.get('id')
        if entry.get('skipped'):
            status = "pulado"
        elif entry.get('done'):
            status = "concluído"
        elif entry.get('last_id'):
            status = "em andamento"
        else:
            status = "pendente"
        id_str = f" (ID {tid})" if tid is not None else ""
        print(f"  {i}. {label}{id_str} — {status}")
        if entry.get('destination_chat'):
            print(f"     Canal: {entry.get('channel_name') or 'Desconhecido'} "
                  f"(ID {entry['destination_chat']})")
        if entry.get('destination_topic_id') is not None:
            print(f"     Tópico no destino: ID {entry['destination_topic_id']}")
        print(f"     Processado: {entry.get('scanned', 0)} | "
              f"Clonadas: {entry.get('cloned', 0)} | "
              f"Ignoradas: {entry.get('ignored', 0)} | "
              f"Erros: {entry.get('errors', 0)} | "
              f"Última mensagem: {entry.get('last_id', 0)}")
    print("==============================\n")


def configure_destinations(client, origin_chat, topics,
                           preset_destination=None, preset_mode=None, assume_yes=False):
    """Define o destino dos topicos selecionados e retorna o modo usado.

    - 1 topico: fluxo antigo (criar canal novo ou usar existente).
    - Varios topicos: supergrupo (forum) com os topicos dentro (padrao),
      um canal separado por topico, ou configuracao manual.
    Retorna 'forum' ou 'separate'.
    """
    active = [t for t in topics if not t.get("skipped")]
    if not active:
        return "separate"

    preset_dest_lower = str(preset_destination).strip().lower() if preset_destination is not None else None
    destination_is_new = preset_dest_lower in (None, "new", "novo", "auto")

    if len(active) == 1:
        entry = active[0]
        if preset_destination is not None:
            if destination_is_new:
                dest, name, desc = create_destination_channel(client, origin_chat, entry.get("id"))
                print(f"Canal de destino: {name} ({dest})")
            else:
                dest_id = normalize_chat_id(preset_destination)
                client.get_input_entity(dest_id)
                full = client(GetFullChannelRequest(dest_id))
                name = full.chats[0].title
                dest, desc = dest_id, "Canal existente"
                print(f"Usando canal existente: {name}")
            entry["destination_chat"] = dest
            entry["channel_name"] = name
            entry["channel_description"] = desc
            return "separate"
        dest, name, desc, _ = get_destination_option(
            client, origin_chat, entry.get("id"), None, assume_yes=assume_yes
        )
        entry["destination_chat"] = dest
        entry["channel_name"] = name
        entry["channel_description"] = desc
        return "separate"

    if preset_mode:
        mode = str(preset_mode).strip().lower()
        mode_map = {
            "forum": "1", "supergrupo": "1", "supergroup": "1", "1": "1",
            "channels": "2", "separate": "2", "canais": "2", "2": "2",
            "manual": "3", "3": "3",
        }
        if mode not in mode_map:
            print(f"[ERRO] Modo de destino inválido: {preset_mode}")
            raise SystemExit(1)
        choice = mode_map[mode]
    elif assume_yes:
        choice = "1"
    else:
        color_print("\n=== CONFIGURAÇÃO DO DESTINO ===", Colors.CYAN)
        print(f"Você selecionou {len(active)} tópicos. Como deseja organizar o destino?")
        print("1 - Criar um supergrupo (fórum) com os tópicos dentro (recomendado)")
        print("2 - Criar um canal separado para cada tópico")
        print("3 - Configurar manualmente cada tópico")
        choice = ask_option("Escolha (1-3)", ["1", "2", "3"], default="1")

    if choice == "1":
        if not destination_is_new:
            print("\n[ERRO] --destination existente não é suportado com vários tópicos.")
            print("Use --destination new ou --mode channels para canais separados.")
            raise SystemExit(1)
        from lamensync_core.forum_destination import create_destination_supergroup

        dest_id, name, desc = create_destination_supergroup(client, origin_chat)
        for entry in topics:
            entry["destination_chat"] = dest_id
            entry["channel_name"] = name
            entry["channel_description"] = desc
            entry["destination_topic_id"] = None
        print("Os tópicos serão criados dentro do supergrupo, um por vez, "
              "imediatamente antes de clonar cada um.")
        return "forum"

    if choice == "2":
        if not destination_is_new:
            print("\n[ERRO] --destination existente não é suportado com vários tópicos.")
            print("Use --destination new ou --mode forum para supergrupo.")
            raise SystemExit(1)
        print("Os canais serão criados automaticamente, um por tópico, "
              "imediatamente antes de clonar cada tópico.")
        return "separate"

    if assume_yes:
        print("Configuração manual por tópico solicitada; informe cada tópico abaixo.")
    for idx, entry in enumerate(topics, start=1):
        if entry.get("skipped"):
            continue
        label = entry.get("title") or "Conversa inteira"
        tid = entry.get("id")
        id_str = f"ID {tid}" if tid is not None else "sem tópico"
        print(f"\n[{idx}/{len(topics)}] {label} ({id_str})")
        while True:
            print("  1 - Criar novo canal automaticamente")
            print("  2 - Usar canal existente")
            print("  3 - Pular este tópico")
            opt = ask_option("  Escolha (1-3)", ["1", "2", "3"], default="1")
            if opt == "1":
                break
            if opt == "3":
                entry["skipped"] = True
                entry["done"] = True
                print("  Tópico pulado.")
                break
            if opt == "2":
                dest_raw = input("  Digite o ID do canal de destino (com ou sem -100): ").strip()
                try:
                    dest_id = normalize_chat_id(dest_raw)
                    if dest_raw.lstrip().isdigit():
                        print(f"  ID interpretado como: {dest_id}")
                    client.get_input_entity(dest_id)
                    full = client(GetFullChannelRequest(dest_id))
                    name = full.chats[0].title
                    entry["destination_chat"] = dest_id
                    entry["destination_topic_id"] = None
                    entry["channel_name"] = name
                    entry["channel_description"] = "Canal existente"
                    print(f"  Usando canal existente: {name}")
                    break
                except Exception as e:
                    print(f"  Erro ao acessar canal de destino: {e}. Tente novamente.")
                    continue
            print("  Opção inválida.")
    return "separate"


def get_destination_option(client, origin_chat, topic_id, state=None, auto_resume=False,
                           assume_yes=False):
    """Obtém a opção de canal de destino (novo, existente ou retomar)"""
    from lamensync_core.content_handler import create_destination_channel

    if not state and assume_yes:
        destination_chat, channel_name, channel_description = create_destination_channel(
            client, origin_chat, topic_id
        )
        return destination_chat, channel_name, channel_description, False

    if state:
        if auto_resume:
            try:
                destination_entity = client.get_input_entity(state['destination_chat'])
                print(f"Retomando no canal: {state.get('channel_name', 'Desconhecido')}")
                return state['destination_chat'], state.get('channel_name', 'Canal desconhecido'), state.get('channel_description', 'Descrição não disponível'), True
            except Exception as e:
                print(f"Erro ao acessar canal de destino salvo: {e}")
                logging.error(f"Erro ao acessar canal de destino no auto-resume: {e}")
                raise SystemExit(1)

        color_print("O que você gostaria de fazer com o canal de destino?", Colors.CYAN)
        print("1 - Retomar clonagem no canal de destino salvo")
        print("2 - Usar um canal de destino diferente")
        print("3 - Criar um novo canal de destino")
        sys.stdout.flush()

        choice = timed_input("Escolha uma opção (1-3) [1]: ", timeout=120, default="1")

        if choice == "1":
            try:
                destination_entity = client.get_input_entity(state['destination_chat'])
                print(f"Retomando no canal: {state.get('channel_name', 'Desconhecido')}")
                return state['destination_chat'], state.get('channel_name', 'Canal desconhecido'), state.get('channel_description', 'Descrição não disponível'), True
            except Exception as e:
                print(f"Erro ao acessar canal de destino salvo: {e}")
                logging.error(f"Erro ao acessar canal de destino salvo: {e}")
                raise SystemExit(1)

        elif choice == "2":
            dest_raw = input("Digite o ID do canal de destino (com ou sem -100): ").strip()
            try:
                destination_chat = normalize_chat_id(dest_raw)
                if dest_raw.lstrip().isdigit():
                    print(f"ID interpretado como: {destination_chat}")
                destination_entity = client.get_input_entity(destination_chat)
                full_channel = client(GetFullChannelRequest(destination_chat))
                channel_name = full_channel.chats[0].title
                channel_description = "Canal existente"
                print(f"Usando canal existente: {channel_name}")
                return destination_chat, channel_name, channel_description, False
            except Exception as e:
                print(f"Erro ao acessar canal de destino: {e}")
                print("Por favor, tente novamente.")
                return get_destination_option(client, origin_chat, topic_id, None)

        elif choice == "3":
            destination_chat, channel_name, channel_description = create_destination_channel(client, origin_chat, topic_id)
            return destination_chat, channel_name, channel_description, False

    else:
        color_print("\n=== CONFIGURAÇÃO DO CANAL DE DESTINO ===", Colors.CYAN)
        print("1 - Criar um novo canal automaticamente")
        print("2 - Usar um canal existente")

        choice = ask_option("Escolha uma opção (1-2)", ["1", "2"], default="1")

        if choice == "1":
            destination_chat, channel_name, channel_description = create_destination_channel(client, origin_chat, topic_id)
            return destination_chat, channel_name, channel_description, False

        elif choice == "2":
            dest_raw = input("Digite o ID do canal de destino (com ou sem -100): ").strip()
            try:
                destination_chat = normalize_chat_id(dest_raw)
                if dest_raw.lstrip().isdigit():
                    print(f"ID interpretado como: {destination_chat}")
                destination_entity = client.get_input_entity(destination_chat)
                full_channel = client(GetFullChannelRequest(destination_chat))
                channel_name = full_channel.chats[0].title
                channel_description = "Canal existente"
                print(f"Usando canal existente: {channel_name}")
                return destination_chat, channel_name, channel_description, False
            except Exception as e:
                print(f"Erro ao acessar canal de destino: {e}")
                print("Por favor, tente novamente.")
                return get_destination_option(client, origin_chat, topic_id, None)

    print("Opção inválida. Tente novamente.")
    return get_destination_option(client, origin_chat, topic_id, state)
