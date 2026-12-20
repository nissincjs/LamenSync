import copy

MEDIA_CAPTION_LIMIT = 1024
TEXT_LIMIT = 4096


def utf16_len(text):
    """Conta unidades UTF-16 (como o Telegram mede offsets/limites)."""
    if not text:
        return 0
    return len(text.encode("utf-16-le")) // 2


def _char_width(ch):
    return 2 if ord(ch) > 0xFFFF else 1


def _utf16_to_py(text, u16_pos):
    """Converte offset UTF-16 para indice Python na string."""
    if u16_pos <= 0:
        return 0
    units = 0
    for i, ch in enumerate(text):
        if units >= u16_pos:
            return i
        units += _char_width(ch)
        if units >= u16_pos:
            return i + 1
    return len(text)


def _choose_split_index(text, max_units):
    units = 0
    end = 0
    for i, ch in enumerate(text):
        w = _char_width(ch)
        if units + w > max_units:
            break
        units += w
        end = i + 1
    if end >= len(text):
        return len(text)
    if end <= 0:
        end = 1
    window_start = max(0, int(end * 0.5))
    for target in ("\n", " "):
        for i in range(end - 1, window_start - 1, -1):
            if text[i] == target:
                return i + 1
    return end


def split_text_entities(text, entities, max_units):
    """Divide texto em blocos <= max_units preservando entidades de formatacao.

    Retorna lista de tuplas (chunk_text, chunk_entities).
    """
    text = text or ""
    entities = list(entities or [])
    if not text:
        return []
    if utf16_len(text) <= max_units:
        return [(text, entities)]

    node_ranges = []
    all_ranges = []
    pos = 0
    n = len(text)
    while pos < n:
        remaining_units = utf16_len(text[pos:])
        if remaining_units <= max_units:
            end = n
        else:
            # Limite em unidades UTF-16 a partir de pos
            units = 0
            end = pos
            while end < n:
                w = _char_width(text[end])
                if units + w > max_units:
                    break
                units += w
                end += 1
            if end < n:
                window_start = pos + max(0, int((end - pos) * 0.5))
                split_at = None
                for target in ("\n", " "):
                    for i in range(end - 1, window_start - 1, -1):
                        if text[i] == target:
                            split_at = i + 1
                            break
                    if split_at is not None:
                        break
                if split_at is not None and split_at > pos:
                    end = split_at
        chunk_text = text[pos:end]
        node_ranges.append((pos, end, chunk_text))
        all_ranges.append((pos, end))
        pos = end

    result = []
    for c_start, c_end, chunk_text in node_ranges:
        chunk_entities = []
        for entity in entities:
            offset = getattr(entity, "offset", 0) or 0
            length = getattr(entity, "length", 0) or 0
            if length <= 0:
                continue
            e_start = _utf16_to_py(text, offset)
            e_end = _utf16_to_py(text, offset + length)
            ov_start = max(e_start, c_start)
            ov_end = min(e_end, c_end)
            if ov_start >= ov_end:
                continue
            new_entity = copy.copy(entity)
            new_entity.offset = utf16_len(text[c_start:ov_start])
            new_entity.length = utf16_len(text[ov_start:ov_end])
            if new_entity.length > 0:
                chunk_entities.append(new_entity)
        result.append((chunk_text, chunk_entities))
    return result
