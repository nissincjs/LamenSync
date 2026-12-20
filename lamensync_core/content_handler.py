import sys
import time
import logging
from telethon.tl.functions.channels import CreateChannelRequest, GetFullChannelRequest
from telethon.errors.rpcerrorlist import FloodWaitError

from lamensync_core.ui_helpers import Colors, color_print, ask_yes_no, ask_option
from lamensync_core.menu_finder import get_topic_name
from lamensync_core.topic_selector import is_forum_chat, list_forum_topics, choose_topics
from lamensync_core.chat_ids import normalize_chat_id


def get_chat_input(client=None, preset_origin=None, preset_topics=None, assume_yes=False):
    if preset_origin is not None:
        try:
            origin_chat = normalize_chat_id(preset_origin)
        except ValueError:
            print(f"ID de origem inválido: {preset_origin}")
            raise SystemExit(1)
        color_print("\n=== CHAT DE ORIGEM ===", Colors.CYAN)
        print(f"Chat de origem: {origin_chat}")
    else:
        color_print("\n=== CONFIGURAÇÃO DO CHAT DE ORIGEM ===", Colors.CYAN)
        origin_chat_raw = input(
            "Digite o ID do chat de origem (com ou sem -100, ex.: -1001234567890 ou 1234567890): "
        ).strip()
        try:
            origin_chat = normalize_chat_id(origin_chat_raw)
        except ValueError:
            print("O ID do chat de origem deve ser um número inteiro.")
            raise SystemExit(1)
        if origin_chat_raw.lstrip().isdigit():
            print(f"ID interpretado como supergrupo/canal: {origin_chat}")

    forum = None
    chat_title = None
    if client is not None:
        try:
            full = client(GetFullChannelRequest(origin_chat))
            chat_title = getattr(full.chats[0], "title", None)
        except Exception as e:
            logging.error(f"Erro ao obter dados do chat de origem: {e}")
        forum = is_forum_chat(client, origin_chat)
        if chat_title:
            print(f"Chat: {chat_title}")

    if forum:
        print("Buscando tópicos do fórum...")
        topics = list_forum_topics(client, origin_chat)
        if preset_topics is not None:
            if not topics:
                if preset_topics == "all":
                    print("Nenhum tópico encontrado no fórum.")
                    raise SystemExit(1)
                selected = []
                for tid in preset_topics:
                    title = get_topic_name(client, origin_chat, tid) if client is not None else None
                    selected.append({"id": tid, "title": title or f"Tópico {tid}",
                                     "pinned": False, "closed": False})
                return origin_chat, selected
            by_id = {t["id"]: t for t in topics}
            if preset_topics == "all":
                selected = list(topics)
            else:
                selected = []
                for tid in preset_topics:
                    if tid in by_id:
                        selected.append(by_id[tid])
                    else:
                        title = get_topic_name(client, origin_chat, tid) if client is not None else None
                        if title is None:
                            print(f"[AVISO] Tópico {tid} não encontrado na lista do fórum; usando mesmo assim.")
                        selected.append({
                            "id": tid,
                            "title": title or f"Tópico {tid}",
                            "pinned": False,
                            "closed": False,
                        })
            if not selected:
                print("Nenhum tópico selecionado.")
                raise SystemExit(1)
            print(f"Tópicos selecionados ({len(selected)}): "
                  + ", ".join(f"{t['title']} ({t['id']})" for t in selected))
            return origin_chat, selected

        if topics:
            print(f"{len(topics)} tópico(s) encontrado(s).")
            selected = choose_topics(topics, chat_title=chat_title)
            if selected is None:
                print("Operação cancelada pelo usuário.")
                raise SystemExit(0)
            return origin_chat, selected
        print("Não foi possível listar os tópicos do fórum. Informe o tópico manualmente.")
    elif forum is False:
        print("Este chat não é um fórum; a conversa inteira será clonada.")
        if preset_topics:
            print("[AVISO] --topics foi ignorado porque o chat não é um fórum.")
        return origin_chat, []

    # Fallback: seleção manual de um tópico (fluxo antigo)
    is_topic = ask_yes_no("É um tópico específico dentro de um grupo/supergrupo?", default="n")
    if is_topic == 's':
        topic_id_str = input("Digite o ID do tópico (o número do tópico): ").strip()
        try:
            topic_id = int(topic_id_str)
            title = None
            if client is not None:
                title = get_topic_name(client, origin_chat, topic_id)
            title = title or f"Tópico {topic_id}"
            print(f"OK: Tópico {topic_id} ({title}) do chat {origin_chat}")
            return origin_chat, [{"id": topic_id, "title": title,
                                  "pinned": False, "closed": False}]
        except ValueError:
            print("ID de tópico inválido. Continuando sem tópico.")

    return origin_chat, []


def create_destination_channel(client, origin_chat_id, topic_id=None, fail_soft=False):
    try:
        origin_full = client(GetFullChannelRequest(origin_chat_id))
        origin_title = origin_full.chats[0].title

        if topic_id:
            discovered_name = get_topic_name(client, origin_chat_id, topic_id)
            if discovered_name:
                channel_title = f"{origin_title} - {discovered_name} - Clone"
                print(f"Nome do tópico: {discovered_name}")
            else:
                channel_title = f"{origin_title} - Tópico {topic_id} - Clone"
                print("Aviso: Não foi possível descobrir o nome do tópico, usando ID.")
        else:
            channel_title = f"{origin_title} - Clone"

        channel = None
        for attempt in range(1, 4):
            try:
                channel = client(CreateChannelRequest(
                    title=channel_title,
                    about="Canal gerado automaticamente para clonagem de mensagens.",
                    megagroup=False
                ))
                break
            except FloodWaitError as e:
                if attempt >= 3:
                    raise
                logging.warning(f"FloodWait {e.seconds}s ao criar canal. Aguardando...")
                print(f"Aguardando {e.seconds}s (limite do Telegram) para criar o canal...")
                time.sleep(e.seconds)

        channel_id = channel.chats[0].id
        channel_description = "Canal gerado automaticamente para clonagem de mensagens."
        print(f"Canal criado: {channel_title} | ID: {channel_id}")
        return channel_id, channel_title, channel_description
    except Exception as e:
        print("\nNão foi possível criar o canal de destino ou acessar o canal de origem.")
        print("Possíveis motivos:")
        print("- Proteção de conteúdo ativada (Restringir salvamento de conteúdo)")
        print("- Canal/grupo de origem privado e sua conta não tem acesso total")
        print("- ID incorreto ou sua conta não é membro do canal/grupo")
        if topic_id:
            print("- ID do tópico pode estar incorreto")
        print(f"Detalhes técnicos: {e}")
        logging.error(f"Erro ao criar canal de destino: {e}")
        if fail_soft:
            return None
        raise SystemExit(1)

ALL_CONTENT_TYPES = ["text", "photo", "video", "audio", "document", "sticker"]
CONTENT_TYPE_LABELS = {
    "text": "texto", "photo": "imagens", "video": "vídeos",
    "audio": "áudios", "document": "documentos", "sticker": "stickers",
}
CONTENT_ALIASES = {
    "all": ALL_CONTENT_TYPES, "tudo": ALL_CONTENT_TYPES, "todos": ALL_CONTENT_TYPES,
    "1": ALL_CONTENT_TYPES,
    "2": ["photo"], "photo": ["photo"], "foto": ["photo"], "fotos": ["photo"],
    "imagem": ["photo"], "imagens": ["photo"], "image": ["photo"], "images": ["photo"],
    "3": ["video"], "video": ["video"], "videos": ["video"], "vídeo": ["video"], "vídeos": ["video"],
    "4": ["audio"], "audio": ["audio"], "audios": ["audio"], "áudio": ["audio"], "áudios": ["audio"],
    "5": ["document"], "document": ["document"], "documents": ["document"],
    "documento": ["document"], "documentos": ["document"], "arquivo": ["document"], "arquivos": ["document"],
    "6": ["text"], "text": ["text"], "texto": ["text"], "textos": ["text"],
    "7": ["sticker"], "sticker": ["sticker"], "stickers": ["sticker"], "figurinha": ["sticker"], "figurinhas": ["sticker"],
}


def parse_content_types(value):
    """Interpreta valor de --content (ex.: 'all', 'text,photo', '1', '3,5')."""
    if value is None:
        return None
    tokens = []
    for part in str(value).replace(";", ",").split(","):
        part = part.strip().lower()
        if part:
            tokens.append(part)
    if not tokens:
        raise ValueError("valor de conteúdo vazio")
    result = []
    for token in tokens:
        if token not in CONTENT_ALIASES:
            raise ValueError(f"tipo de conteúdo inválido: {token}")
        for item in CONTENT_ALIASES[token]:
            if item not in result:
                result.append(item)
    return result


def format_content_types(types):
    return ", ".join(CONTENT_TYPE_LABELS.get(t, t) for t in types)


def select_content_type(preset=None, assume_yes=False):
    if preset is not None:
        types = [t for t in preset if t in ALL_CONTENT_TYPES]
        print(f"Conteúdo selecionado: {format_content_types(types)}")
        return types
    if assume_yes:
        print(f"Conteúdo selecionado: {format_content_types(ALL_CONTENT_TYPES)}")
        return list(ALL_CONTENT_TYPES)

    color_print("\nO que deseja clonar?", Colors.CYAN)
    print("1 - Tudo (texto, imagens, vídeos, áudios, documentos, stickers)")
    print("2 - Apenas imagens")
    print("3 - Apenas vídeos")
    print("4 - Apenas áudios")
    print("5 - Apenas documentos")
    print("6 - Apenas texto")
    print("7 - Apenas stickers")
    choice = ask_option("\nEscolha (1-7)", [str(i) for i in range(1, 8)], default="1")
    return list(CONTENT_ALIASES[choice])
