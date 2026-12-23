"""Внешние ссылки центра управления: поиск The Pirate Bay в системном браузере.

Никакой загрузки или встроенного браузера: формируется обычная https-ссылка
на страницу поиска thepiratebay.org и открывается средствами ОС.
"""
from __future__ import annotations

from urllib.parse import urlencode

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

TRACKER_SEARCH_URL = "https://thepiratebay.org/search.php"
MAX_QUERY_LENGTH = 200


def clean_query(value: object) -> str:
    """Убрать переводы строк/лишние пробелы и ограничить длину запроса."""
    text = str(value or "").replace("\x00", " ")
    if "://" in text or "\\" in text or text.startswith("/"):
        return ""
    return " ".join(text.split())[:MAX_QUERY_LENGTH].strip()


def tracker_search_url(query: object = "") -> str:
    """URL поиска The Pirate Bay; пустой запрос открывает форму поиска трекера."""
    text = clean_query(query)
    if not text:
        return TRACKER_SEARCH_URL
    return TRACKER_SEARCH_URL + "?" + urlencode({"q": text})


def open_url(url: str) -> bool:
    """Открыть ссылку в браузере по умолчанию."""
    try:
        return bool(QDesktopServices.openUrl(QUrl(url)))
    except Exception:  # noqa: BLE001
        return False
