import re

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _emit_full_words(raw_text: str | None, *, seen: set[str], out: list[str], max_tokens: int) -> list[str]:
    words: list[str] = []
    if not raw_text:
        return words
    for word in _TOKEN_RE.findall(raw_text.lower()):
        words.append(word)
        if len(out) < max_tokens and word not in seen:
            seen.add(word)
            out.append(word)
    return words


def _emit_prefixes(words: list[str], *, min_prefix: int, seen: set[str], out: list[str], max_tokens: int) -> None:
    for word in words:
        upper = min(len(word), 12)
        for prefix_len in range(min_prefix, upper + 1):
            if len(out) >= max_tokens:
                return
            prefix = word[:prefix_len]
            if prefix not in seen:
                seen.add(prefix)
                out.append(prefix)


def build_message_search_tokens(
    text_body: str | None,
    media_filename: str | None,
    *,
    max_tokens: int = 150,
) -> list[str]:
    """Build bounded lowercase word and prefix tokens for Firestore array-contains search."""
    seen: set[str] = set()
    out: list[str] = []
    # Index all full words first so long messages never drop later keywords before prefix expansion.
    file_words = _emit_full_words(media_filename, seen=seen, out=out, max_tokens=max_tokens)
    text_words = _emit_full_words(text_body, seen=seen, out=out, max_tokens=max_tokens)
    _emit_prefixes(file_words, min_prefix=2, seen=seen, out=out, max_tokens=max_tokens)
    _emit_prefixes(text_words, min_prefix=2, seen=seen, out=out, max_tokens=max_tokens)
    return out


def extract_anchor_token(query: str) -> str | None:
    """Pick the most selective alphanumeric token (>= 2 chars) to query Firestore."""
    words = [w for w in _TOKEN_RE.findall((query or "").lower()) if len(w) >= 2]
    if not words:
        return None
    return max(words, key=len)


def matches_message_query(
    query: str,
    text_body: str | None,
    media_filename: str | None,
) -> tuple[bool, int]:
    """Return (matched, rank_tier) where lower rank_tier indicates a stronger match."""
    q_clean = " ".join((query or "").strip().lower().split())
    if len(q_clean) < 2:
        return False, 99

    file_lower = (media_filename or "").lower()
    file_normalized = " ".join(_TOKEN_RE.findall(file_lower))
    text_lower = (text_body or "").lower()

    if file_lower and (q_clean in file_lower or q_clean in file_normalized):
        return True, 0
    if text_lower and q_clean in text_lower:
        return True, 1

    query_words = _TOKEN_RE.findall(q_clean)
    if not query_words:
        return False, 99

    combined_words = _TOKEN_RE.findall(f"{file_lower} {text_lower}")
    if all(any(cw.startswith(qw) for cw in combined_words) for qw in query_words):
        return True, 2
    return False, 99


def build_message_snippet(
    query: str,
    text_body: str | None,
    media_filename: str | None,
    *,
    max_len: int = 120,
) -> str:
    """Build a concise display snippet centered on the matched text or filename."""
    clean_file = (media_filename or "").strip()
    clean_text = " ".join((text_body or "").split())
    q_lower = " ".join((query or "").strip().lower().split())

    if clean_file:
        file_lower = clean_file.lower()
        file_words = _TOKEN_RE.findall(file_lower)
        file_normalized = " ".join(file_words)
        q_words = _TOKEN_RE.findall(q_lower)
        file_matched = bool(
            q_lower
            and (
                q_lower in file_lower
                or q_lower in file_normalized
                or (q_words and all(any(fw.startswith(qw) for fw in file_words) for qw in q_words))
            )
        )
        if not clean_text or file_matched:
            return clean_file[:max_len]

    if not clean_text:
        return clean_file[:max_len]

    if len(clean_text) <= max_len:
        return clean_text

    pos = clean_text.lower().find(q_lower) if q_lower else -1
    if pos < 0:
        return clean_text[: max_len - 3].rstrip() + "..."

    half = max(10, (max_len - len(q_lower)) // 2)
    start = max(0, pos - half)
    end = min(len(clean_text), start + max_len)
    if end - start < max_len:
        start = max(0, end - max_len)

    snippet = clean_text[start:end].strip()
    if start > 0:
        snippet = "..." + snippet
    if end < len(clean_text):
        snippet = snippet + "..."
    return snippet
