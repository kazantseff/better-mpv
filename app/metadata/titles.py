from __future__ import annotations

import difflib
import re
from typing import Any


def normalize_title(value: Any) -> str:
    text = str(value or "").lower().replace("ё", "е")
    text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE)
    return " ".join(text.split())


def _clean_title(value: Any) -> str:
    """Нормализовать название эпизода; пустые и N/A не считаются названием."""
    if not isinstance(value, str):
        return ""
    text = " ".join(value.replace("\x00", " ").split())
    if not text or text.upper() in ("N/A", "NONE", "NULL"):
        return ""
    return text[:200]


def has_cyrillic(text: Any) -> bool:
    return any("\u0400" <= ch <= "\u04ff" for ch in str(text or ""))


def title_score(query: str, names: list[str]) -> float:
    q = normalize_title(query)
    if not q:
        return 0.0
    best = 0.0
    q_tokens = set(q.split())
    for raw in names:
        n = normalize_title(raw)
        if not n:
            continue
        if q == n:
            return 1.0
        if n.startswith(q) or q.startswith(n):
            score = 0.85 + 0.1 * min(len(q), len(n)) / max(len(q), len(n))
        else:
            ratio = difflib.SequenceMatcher(None, q, n).ratio()
            n_tokens = set(n.split())
            union = q_tokens | n_tokens
            jaccard = len(q_tokens & n_tokens) / len(q_tokens | n_tokens) if union else 0.0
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
