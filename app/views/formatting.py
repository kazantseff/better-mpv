from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from i18n import language, tr

KIND_LABELS = {
    "opening": "Опенинг",
    "recap": "Рекап",
    "ending": "Титры",
    "preview": "Превью",
}


def fmt_time(seconds: Any) -> str:
    total = max(0, int(float(seconds or 0)))
    hours, remainder = divmod(total, 3600)
    minutes, remaining_seconds = divmod(remainder, 60)
    return (
        f"{hours}:{minutes:02d}:{remaining_seconds:02d}"
        if hours > 0
        else f"{minutes}:{remaining_seconds:02d}"
    )


def fmt_human(seconds: Any) -> str:
    total = max(0, int(float(seconds or 0)))
    if total < 60:
        return tr("меньше минуты")
    mins = int(round(total / 60.0))
    if mins < 60:
        return tr("{} мин").format(mins)
    hours, minutes = divmod(mins, 60)
    return tr("{} ч {} мин").format(hours, minutes) if minutes else tr("{} ч").format(hours)


def fmt_bytes(value: Any) -> str:
    size = max(0.0, float(value or 0))
    if size < 1024:
        return tr("{} Б").format(int(size))
    for unit in (tr("КБ"), tr("МБ"), tr("ГБ"), tr("ТБ")):
        size /= 1024.0
        if size < 1024 or unit == tr("ТБ"):
            return f"{round(size)} {unit}" if size >= 10 else f"{size:.1f} {unit}"
    return tr("{:.1f} ГБ").format(size)


def rel_time(timestamp: Any) -> str:
    ts = float(timestamp or 0)
    if ts <= 0:
        return "—"
    diff = max(0.0, time.time() - ts)
    if diff < 60:
        return tr("только что")
    if diff < 3600:
        return tr("{} мин назад").format(int(diff // 60))
    if diff < 86400:
        return tr("{} ч назад").format(int(diff // 3600))
    if diff < 2 * 86400:
        return tr("вчера")
    return time.strftime("%d.%m.%Y", time.localtime(ts))


def plural(count: Any, one: str, few: str, many: str) -> str:
    n = abs(int(count or 0))
    if language() == "en":
        return one if n == 1 else many
    n10, n100 = n % 10, n % 100
    if n10 == 1 and n100 != 11:
        return one
    if 2 <= n10 <= 4 and not (12 <= n100 <= 14):
        return few
    return many


def hue_for(value: Any) -> int:
    text = str(value or "")
    acc = 0
    for index, ch in enumerate(text):
        acc = (acc * 31 + ord(ch) + index * 17) % 3600
    return acc % 360


def initials(title: Any) -> str:
    words = str(title or "?").split()
    if not words:
        return "?"
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[1][0]).upper()


def local_file_url(path: Any) -> str:
    if not path:
        return ""
    try:
        local_path = Path(path)
        if not local_path.is_file():
            return ""
        return local_path.resolve().as_uri()
    except (OSError, ValueError):
        return ""


def kind_label(kind: Any) -> str:
    return tr(KIND_LABELS.get(str(kind or ""), "Фрагмент"))


def lang_label(lang: Any, external: bool = False, track_type: str = "audio") -> str:
    text = str(lang or "").strip()
    mapping = {
        "rus": "RU",
        "ru": "RU",
        "eng": "EN",
        "en": "EN",
        "jpn": "JP",
        "ja": "JP",
        "jpa": "JP",
        "ukr": "UK",
        "uk": "UK",
        "ger": "DE",
        "deu": "DE",
        "fra": "FR",
        "fre": "FR",
        "spa": "ES",
        "esp": "ES",
        "ita": "IT",
        "por": "PT",
        "pol": "PL",
        "zho": "ZH",
        "chi": "ZH",
        "kor": "KO",
        "und": "—",
    }
    lower = text.lower()
    if lower in mapping:
        return mapping[lower]
    if text:
        return text.upper()[:3]
    if external:
        return "EXT"
    return "AUD" if track_type == "audio" else "SUB"
