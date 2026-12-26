"""Build page headings without accessing Qt objects."""

from i18n import tr


def show_header(selected):
    if selected:
        title = selected.get("displayTitle") or selected.get("folder") or tr("Сериал")
        parts = [selected.get("kindLabel") or tr("Сериал")]
        original = str(selected.get("originalTitle") or "").strip()
        if original and original != title:
            parts.append(original)
        year = str(selected.get("yearText") or "").strip()
        if year:
            parts.append(year)
        subtitle = " · ".join(part for part in parts if part)
    else:
        title = tr("Сериал")
        subtitle = ""
    return title, subtitle


def player_header(player):
    title = tr("Сейчас в плеере")
    current = player.get("current")
    if player.get("playerState") == "playing" and current:
        show = str(current.get("showTitle") or "").strip()
        sub = str(current.get("subtitle") or "").strip()
        if not sub:
            sub = str(current.get("filename") or "").strip()
        subtitle = f"{show} · {sub}".strip(" ·") if sub and sub != show else show
    elif player.get("running"):
        subtitle = tr("mpv запущен, файл не открыт")
    else:
        subtitle = tr("mpv не запущен")
    return title, subtitle
