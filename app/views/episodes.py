from __future__ import annotations

import re
from functools import lru_cache

from i18n import tr
from library.models import Episode, LibraryShow
from metadata.models import MetadataReader
from views.formatting import (
    fmt_time,
    local_file_url,
)
from views.models import EpisodeView, RatingFields


def _episode_title(
    tmdb: MetadataReader | None, show: LibraryShow, season: int | None, episode: int | None
) -> str:
    """Get the episode title from the local metadata cache."""
    if tmdb is None or not isinstance(show, dict) or not show:
        return ""
    try:
        return str(tmdb.episode_title(show, season, episode) or "")
    except (AttributeError, OSError, TypeError, ValueError, KeyError):
        return ""


def _episode_still_url(
    tmdb: MetadataReader | None, show: LibraryShow, season: int | None, episode: int | None
) -> str:
    """Return the URL of a downloaded episode still when available."""
    if tmdb is None or not isinstance(show, dict) or not show:
        return ""
    try:
        path = tmdb.still_file(show, season, episode)
    except (AttributeError, OSError, TypeError, ValueError, KeyError):
        path = None
    return local_file_url(path) if path is not None else ""


def _episode_rating_fields(
    tmdb: MetadataReader | None, show: LibraryShow, season: int | None, episode: int | None
) -> RatingFields:
    """Project the cached rating without network access."""
    info = None
    if tmdb is not None and isinstance(show, dict) and show:
        try:
            info = tmdb.episode_rating(show, season, episode)
        except (AttributeError, OSError, TypeError, ValueError, KeyError):
            info = None
    if not isinstance(info, dict):
        return {"hasRating": False, "rating": 0.0, "ratingText": "", "ratingVotes": 0, "ratingSource": ""}
    rating = info.get("rating")
    if isinstance(rating, bool) or not isinstance(rating, (int, float)) or not (0 < float(rating) <= 10):
        return {"hasRating": False, "rating": 0.0, "ratingText": "", "ratingVotes": 0, "ratingSource": ""}
    votes = max(0, int(info.get("votes") or 0))
    source = str(info.get("source") or "TMDB").strip() or "TMDB"
    value = round(float(rating), 1)
    return {
        "hasRating": True,
        "rating": value,
        "ratingText": f"{value:.1f}",
        "ratingVotes": votes,
        "ratingSource": source,
    }


def build_episode_view(episode: Episode, index: int) -> EpisodeView:
    progress = episode.get("progress")
    number = int(episode.get("episode") or 0) or (index + 1)
    finished = bool(progress and progress.get("finished"))
    partial = bool(progress and not finished and float(progress.get("position") or 0) > 0)
    percent = float(progress.get("percent") or 0) if progress else 0.0
    percent_int = int(round(max(0.0, min(1.0, percent)) * 100))
    position = float(progress.get("position") or 0) if progress else 0.0
    duration = float(progress.get("duration") or 0) if progress else 0.0

    if finished:
        state = "done"
        state_label = tr("Просмотрено")
        button_label = tr("Смотреть")
        action_restart = True
        progress_percent = 100
        progress_text = tr("Просмотрено")
    elif partial:
        percent_int = min(percent_int, 99)
        state = "partial"
        state_label = f"{percent_int}%"
        button_label = tr("Продолжить")
        action_restart = False
        progress_percent = percent_int
        progress_text = f"{fmt_time(position)} / {fmt_time(duration)}" if duration > 0 else ""
        if duration <= 0:
            progress_text = fmt_time(position)
            state_label = tr("Начато")
    else:
        state = "idle"
        state_label = tr("Не начато")
        button_label = tr("Смотреть")
        action_restart = True
        progress_percent = 0
        progress_text = ""

    return {
        "id": episode["id"],
        "playCount": episode.get("watch_count", 0),
        "path": episode["path"],
        "filename": episode["filename"],
        "missing": episode.get("missing", False),
        "season": int(episode.get("season") or 0),
        "episode": int(episode.get("episode") or 0),
        "label": episode["label"],
        "numberText": f"{number:02d}",
        "hasProgress": bool(progress),
        "finished": finished,
        "partial": partial,
        "percentInt": percent_int,
        "state": state,
        "stateLabel": state_label,
        "buttonLabel": button_label,
        "actionRestart": action_restart,
        "progressPercent": progress_percent,
        "progressText": progress_text,
        "green": finished,
        "hasRating": False,
        "rating": 0.0,
        "ratingText": "",
        "ratingVotes": 0,
        "ratingSource": "",
        "stillUrl": "",
        "episodeTitle": "",
    }


@lru_cache(maxsize=16384)
def quality_labels(name):
    labels = set()
    for match in re.finditer(
        r"(?<!\d)(2160|1440|1080|720|576|480)(?:[pi]|(?!\d))|(?<![a-z0-9])4k(?![a-z0-9])", name, re.I
    ):
        labels.add((match.group(1) or "2160") + "p")
    return frozenset(labels)
