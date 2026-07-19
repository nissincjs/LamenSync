import sys
import logging
from telethon.tl.functions.channels import CreateChannelRequest, GetFullChannelRequest

from lamensync_core.ui_helpers import Colors, color_print
from lamensync_core.menu_finder import get_topic_name

def get_chat_input():
    color_print("\n=== CONFIGURAÇÃO DO CHAT DE ORIGEM ===", Colors.CYAN)
    origin_chat = input("Digite o ID do chat de origem (ID numérico, ex.: -1001234567890): ").strip()
    is_topic = input("É um tópico específico dentro de um grupo/supergrupo? (s/n): ").strip().lower()
    topic_id = None
    if is_topic in ('s', 'sim', 'y', 'yes'):
        topic_id_str = input("Digite o ID do tópico (o número do tópico): ").strip()
        try:
            topic_id = int(topic_id_str)
            print(f"OK: Tópico {topic_id} do chat {origin_chat}")
        except ValueError:
            print("ID de tópico inválido. Continuando sem tópico.")
            topic_id = None
    try:
        origin_chat = int(origin_chat)
        return origin_chat, topic_id
    except ValueError:
        print("O ID do chat de origem deve ser um número inteiro.")
        raise SystemExit(1)

def create_destination_channel(client, origin_chat_id, topic_id=None):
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

        channel = client(CreateChannelRequest(
            title=channel_title,
            about="Canal gerado automaticamente para clonagem de mensagens.",
            megagroup=False
        ))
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
        raise SystemExit(1)

def select_content_type():
    color_print("\nO que deseja clonar?", Colors.CYAN)
    print("1 - Tudo (texto, imagens, vídeos, áudios, documentos, stickers)")
    print("2 - Apenas imagens")
    print("3 - Apenas vídeos")
    print("4 - Apenas áudios")
    print("5 - Apenas documentos")
    print("6 - Apenas texto")
    print("7 - Apenas stickers")
    choice = input("\nEscolha (1-7, default=1): ").strip() or "1"
    mapping = {
        "1": ["text", "photo", "video", "audio", "document", "sticker"],
        "2": ["photo"],
        "3": ["video"],
        "4": ["audio"],
        "5": ["document"],
        "6": ["text"],
        "7": ["sticker"],
    }
    if choice in mapping:
        return mapping[choice]
    print("Opção inválida.")
    return select_content_type()
