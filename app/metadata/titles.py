from __future__ import annotations

import difflib
import re
from typing import Any


def normalize_title(value: Any) -> str:
    text = str(value or "").lower().replace("ё", "е")
    text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE)
    return " ".join(text.split())


def _clean_title(value: Any) -> str:
    """Treat empty episode titles and N/A as missing."""
    if not isinstance(value, str):
        return ""
    text = " ".join(value.replace("\x00", " ").split())
    if not text or text.upper() in ("N/A", "NONE", "NULL"):
        return ""
    return text[:200]


def has_cyrillic(text: Any) -> bool:
    return any("\u0400" <= ch <= "\u04ff" for ch in str(text or ""))


def title_score(query: str, names: list[str]) -> float:
    normalized_query = normalize_title(query)
    if not normalized_query:
        return 0.0
    best = 0.0
    query_tokens = set(normalized_query.split())
    for raw in names:
        normalized_title = normalize_title(raw)
        if not normalized_title:
            continue
        if normalized_query == normalized_title:
            return 1.0
        if normalized_title.startswith(normalized_query) or normalized_query.startswith(normalized_title):
            score = 0.85 + 0.1 * min(len(normalized_query), len(normalized_title)) / max(
                len(normalized_query), len(normalized_title)
            )
        else:
            ratio = difflib.SequenceMatcher(None, normalized_query, normalized_title).ratio()
            title_tokens = set(normalized_title.split())
            union = query_tokens | title_tokens
            jaccard = len(query_tokens & title_tokens) / len(query_tokens | title_tokens) if union else 0.0
            score = max(ratio, 0.6 * ratio + 0.4 * jaccard)
        if score > best:
            best = score
    return best


def _suggestion_queries(title):
    """Broaden a failed TMDB query, then rank the results against the original input."""
    yield title
    if len(title) < 4:
        return
    # Accidental key repeats. Try one change at a time to preserve valid double letters.
    for match in re.finditer(r"([^\W\d_])\1+", title):
        yield title[: match.start()] + title[match.start() + 1 :]
    words = title.split()
    if len(words) > 1:
        yield " ".join(words[:-1])
        yield " ".join(words[1:])
        yield max(words, key=len)
    else:
        yield title[: max(2, len(title) * 2 // 3)]
        yield title[: max(2, len(title) // 2)]
