import time
import logging

from telethon.errors.rpcerrorlist import FloodWaitError
from telethon.tl.functions.channels import (
    CreateChannelRequest,
    GetFullChannelRequest,
    ToggleForumRequest,
)
from telethon.tl.functions.messages import (
    CreateForumTopicRequest,
    EditForumTopicRequest,
)

from lamensync_core.topic_selector import list_forum_topics

ABOUT_TEXT = "Supergrupo gerado automaticamente para clonagem de mensagens."


def _create_channel_with_retry(client, title, about, forum):
    last_error = None
    for attempt in range(1, 4):
        try:
            kwargs = dict(title=title, about=about, megagroup=True)
            if forum:
                kwargs["forum"] = True
            return client(CreateChannelRequest(**kwargs))
        except FloodWaitError as e:
            last_error = e
            if attempt >= 3:
                raise
            logging.warning(f"FloodWait {e.seconds}s ao criar supergrupo. Aguardando...")
            print(f"Aguardando {e.seconds}s (limite do Telegram) para criar o supergrupo...")
            time.sleep(e.seconds)
        except TypeError:
            # Versoes mais antigas do Telethon podem nao aceitar o parametro forum
            if forum:
                return _create_channel_with_retry(client, title, about, forum=False)
            raise
    raise last_error


def create_destination_supergroup(client, origin_chat_id, fail_soft=False):
    """Cria um supergrupo com forum ativado, pronto para receber os topicos."""
    try:
        origin_full = client(GetFullChannelRequest(origin_chat_id))
        origin_title = origin_full.chats[0].title
        title = f"{origin_title} - Clone"

        result = _create_channel_with_retry(client, title, ABOUT_TEXT, forum=True)
        dest_id = result.chats[0].id
        chat = result.chats[0]

        if getattr(chat, "forum", None) is not True:
            try:
                channel = client.get_input_entity(dest_id)
                client(ToggleForumRequest(channel=channel, enabled=True, tabs=False, sidebar=False))
            except Exception as e:
                # Se ja estiver ativado, o Telegram pode reclamar; validamos abaixo.
                logging.warning(f"ToggleForumRequest retornou erro (verificando estado): {e}")

        enabled = bool(getattr(chat, "forum", False))
        if not enabled:
            try:
                check = client(GetFullChannelRequest(dest_id))
                check_chat = check.chats[0] if getattr(check, "chats", None) else None
                enabled = bool(getattr(check_chat, "forum", False))
            except Exception as e:
                logging.error(f"Erro ao verificar se o supergrupo e forum: {e}")

        if not enabled:
            raise RuntimeError("O supergrupo foi criado, mas o modo de tópicos não ficou ativo.")

        print(f"Supergrupo criado: {title} | ID: {dest_id}")
        return dest_id, title, ABOUT_TEXT
    except Exception as e:
        print("\nNão foi possível criar o supergrupo de destino ou acessar o chat de origem.")
        print("Possíveis motivos:")
        print("- Proteção de conteúdo ativada (Restringir salvamento de conteúdo)")
        print("- Chat de origem privado e sua conta não tem acesso total")
        print("- ID incorreto ou sua conta não é membro do chat/grupo")
        print("- Sua conta pode não ter permissão para criar fóruns/supergrupos")
        print(f"Detalhes técnicos: {e}")
        logging.error(f"Erro ao criar supergrupo de destino: {e}")
        if fail_soft:
            return None
        raise SystemExit(1)


def _extract_created_topic_id(client, result, dest_chat, title):
    """Extrai o ID do topico criado a partir da resposta Updates."""
    updates = getattr(result, "updates", None) or []

    # 1) Mensagem de servico com MessageActionTopicCreate
    for update in updates:
        message = getattr(update, "message", None)
        action = getattr(message, "action", None)
        if action is not None and type(action).__name__ == "MessageActionTopicCreate":
            tid = getattr(message, "id", None)
            if tid:
                return tid

    # 2) UpdateMessageID (id da mensagem de servico = id do topico)
    for update in updates:
        if type(update).__name__ == "UpdateMessageID":
            tid = getattr(update, "id", None)
            if tid:
                return tid

    # 3) Fallback: buscar na lista de topicos do destino pelo titulo
    try:
        topics = list_forum_topics(client, dest_chat)
        wanted = (title or "").strip()
        matches = [t for t in reversed(topics) if (t.get("title") or "").strip() == wanted]
        if matches:
            return matches[0]["id"]
    except Exception as e:
        logging.error(f"Erro ao buscar topico criado no destino: {e}")
    return None


def create_destination_topic(client, dest_chat, title, closed=False, fail_soft=False):
    """Cria um topico no supergrupo de destino e retorna o ID do topico."""
    safe_title = (title or "Tópico")[:128]
    try:
        channel = client.get_input_entity(dest_chat)
        result = None
        for attempt in range(1, 4):
            try:
                result = client(CreateForumTopicRequest(peer=channel, title=safe_title))
                break
            except FloodWaitError as e:
                if attempt >= 3:
                    raise
                logging.warning(f"FloodWait {e.seconds}s ao criar topico. Aguardando...")
                print(f"Aguardando {e.seconds}s (limite do Telegram) para criar o tópico...")
                time.sleep(e.seconds)

        topic_id = _extract_created_topic_id(client, result, dest_chat, safe_title)
        if not topic_id:
            raise RuntimeError("Não foi possível descobrir o ID do tópico criado.")

        if closed:
            try:
                client(EditForumTopicRequest(peer=channel, topic_id=topic_id, closed=True))
            except Exception as e:
                logging.warning(f"Não foi possível marcar o tópico {topic_id} como fechado: {e}")

        print(f"Tópico criado no supergrupo: {safe_title} | ID: {topic_id}")
        return topic_id
    except Exception as e:
        print(f"\nNão foi possível criar o tópico '{safe_title}' no supergrupo de destino.")
        print(f"Detalhes técnicos: {e}")
        logging.error(f"Erro ao criar tópico de destino '{safe_title}': {e}")
        if fail_soft:
            return None
        raise SystemExit(1)
