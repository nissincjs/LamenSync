def normalize_chat_id(raw):
    """Normaliza IDs de chats/canais do Telegram.

    Aceita:
      - -1002068756234  -> mantem
      - 2068756234      -> -1002068756234 (supergrupo/canal sem o prefixo -100)
      - -123456789      -> mantem (grupo comum / outro ID negativo)
    """
    text = "".join(str(raw).strip().split())
    if not text:
        raise ValueError("ID vazio")
    if text.startswith("+"):
        text = text[1:]
    digits = text[1:] if text.startswith("-") else text
    if not digits.isdigit():
        raise ValueError(f"ID inválido: {raw!r}")
    if text.startswith("-"):
        return int(text)
    return int("-100" + text)
