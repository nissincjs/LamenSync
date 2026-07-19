import logging

def get_topic_name(client, chat_id, topic_id):
    try:
        try:
            topic_message = client.get_messages(chat_id, ids=topic_id)
            if topic_message and hasattr(topic_message, 'action') and getattr(topic_message.action, 'title', None):
                return topic_message.action.title
        except Exception:
            pass
        try:
            root_msg = client.get_messages(chat_id, ids=topic_id)
            if root_msg and root_msg.message:
                first_line = root_msg.message.split('\n')[0].strip()
                if 0 < len(first_line) < 100:
                    return first_line
        except Exception:
            pass
        return None
    except Exception as e:
        logging.error(f"Erro ao buscar nome do tópico: {e}")
        return None

def get_menu_from_channel(client, origin_chat_id, topic_id=None):
    try:
        if not topic_id:
            try:
                from telethon.tl.functions.channels import GetFullChannelRequest
                full_channel = client(GetFullChannelRequest(origin_chat_id))
                pinned_msg_id = getattr(full_channel.full_chat, 'pinned_msg_id', None)
                if pinned_msg_id:
                    pinned_msg = client.get_messages(origin_chat_id, ids=pinned_msg_id)
                    txt = (getattr(pinned_msg, "text", None) or getattr(pinned_msg, "message", None))
                    if txt:
                        return (txt, pinned_msg.id)
            except Exception:
                pass

        keywords = ["menu", "navegação", "clique aqui", "#", "conteúdo"]
        if topic_id:
            for m in client.iter_messages(origin_chat_id, reply_to=topic_id, reverse=True, limit=20):
                content = (getattr(m, "text", None) or getattr(m, "message", None) or "").lower()
                if any(kw in content for kw in keywords):
                    if len(content) > 100 or content.count("#") > 3 or content.count("http") > 2:
                        return ((m.text or m.message), m.id)
        else:
            for m in client.iter_messages(origin_chat_id, reverse=True, limit=20):
                content = (getattr(m, "text", None) or getattr(m, "message", None) or "").lower()
                if any(kw in content for kw in keywords):
                    if len(content) > 100 or content.count("#") > 3 or content.count("http") > 2:
                        return ((m.text or m.message), m.id)
        return (None, None)
    except Exception as e:
        logging.error(f"Erro ao buscar menu: {e}")
        return (None, None)
