"""Build HTTPS search URLs and open them in the system browser."""

from __future__ import annotations

from urllib.parse import urlencode

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

TRACKER_SEARCH_URL = "https://thepiratebay.org/search.php"
MAX_QUERY_LENGTH = 200


def clean_query(value: object) -> str:
    """Normalize whitespace and bound the query length."""
    text = str(value or "").replace("\x00", " ")
    if "://" in text or "\\" in text or text.startswith("/"):
        return ""
    return " ".join(text.split())[:MAX_QUERY_LENGTH].strip()


def tracker_search_url(query: object = "") -> str:
    """Build a search URL or open the search form for an empty query."""
    text = clean_query(query)
    if not text:
        return TRACKER_SEARCH_URL
    return TRACKER_SEARCH_URL + "?" + urlencode({"q": text})


def open_url(url: str) -> bool:
    """Open the link in the default browser."""
    try:
        return bool(QDesktopServices.openUrl(QUrl(url)))
    except (RuntimeError, TypeError):
        return False
