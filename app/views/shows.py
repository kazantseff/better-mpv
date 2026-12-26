"""Project shows, seasons and episodes for QML."""

from __future__ import annotations

import re
from functools import lru_cache

from i18n import tr
from library.models import Episode, LibraryShow
from metadata.models import CachedMetadata, MetadataReader
from views.formatting import (
    fmt_time,
    hue_for,
    initials,
    local_file_url,
    plural,
)
from views.models import (
    EpisodeView,
    ProgressView,
    RatingFields,
    SeasonView,
    ShowActions,
    ShowMetadataView,
    ShowView,
)
from views.progress import build_progress_model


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


def _build_seasons(
    show: LibraryShow, tmdb: MetadataReader | None
) -> tuple[list[SeasonView], EpisodeView | None]:
    by_season: dict[int, list[EpisodeView]] = {}
    first_playable = None
    is_movie = show.get("kind") == "movie"
    for index, episode in enumerate(show.get("episodes") or []):
        view = build_episode_view(episode, index)
        view.update(_episode_rating_fields(tmdb, show, view["season"], view["episode"]))
        view["stillUrl"] = _episode_still_url(tmdb, show, view["season"], view["episode"])
        if not is_movie:
            view["episodeTitle"] = _episode_title(tmdb, show, view["season"], view["episode"])
        by_season.setdefault(view["season"], []).append(view)
        if first_playable is None and not view["missing"]:
            first_playable = view
    seasons: list[SeasonView] = []
    for season_info in show.get("seasons") or []:
        season_number = int(season_info.get("season") or 0)
        episodes = by_season.get(season_number, [])
        seasons.append(
            {
                "season": season_number,
                "label": season_info.get("label") or tr("Сезон {}").format(season_number),
                "episodeCount": int(season_info.get("episode_count") or len(episodes)),
                "watchedCount": int(season_info.get("completed_episode_count") or 0),
                "progressText": f"{int(season_info.get('completed_episode_count') or 0)}/{int(season_info.get('episode_count') or len(episodes))}",
                "episodes": episodes,
            }
        )

    return seasons, first_playable


def _show_actions(
    show: LibraryShow, progress: ProgressView | None, first_playable: EpisodeView | None
) -> ShowActions:
    if progress:
        primary_label = progress["primaryLabel"]
        primary_path = progress["primaryPath"]
        restart_label = progress["restartLabel"]
        restart_path = progress["restartPath"]
    else:
        first_label = first_playable["label"] if first_playable else ""
        primary_label = tr("Смотреть · {}").format(first_label) if first_label else tr("Смотреть")
        primary_path = first_playable["path"] if first_playable else ""
        restart_label = ""
        restart_path = ""

    movie = show.get("kind") == "movie"
    if movie:
        primary_label = tr("Смотреть")
        if progress:
            primary_label = tr("Смотреть сначала") if progress["finished"] else tr("Продолжить")
            progress.update(
                {
                    "primaryLabel": primary_label,
                    "restartLabel": "" if progress["finished"] else tr("Сначала"),
                    "cardStatus": tr("Просмотрено")
                    if progress["finished"]
                    else tr("{}% фильма").format(progress["percentInt"]),
                    "caption": tr("Просмотрено") if progress["finished"] else progress["caption"],
                    "statusLine": tr("Просмотрено") if progress["finished"] else progress["statusLine"],
                }
            )
        restart_label = progress["restartLabel"] if progress else ""
    missing = show.get("missing", False)
    fileless = bool(show.get("fileless"))
    if fileless:
        primary_label = ""
    if missing:
        primary_path = restart_path = restart_label = ""
        if progress:
            progress.update({"primaryPath": "", "restartPath": "", "restartLabel": "", "showNext": False})
    return {
        "primaryLabel": primary_label,
        "primaryPath": primary_path,
        "restartLabel": restart_label,
        "restartPath": restart_path,
    }


def _show_metadata(show: LibraryShow, tmdb: MetadataReader | None) -> ShowMetadataView:
    movie = show.get("kind") == "movie"
    title = show.get("folder") or ""
    entry = tmdb.cached(show) if tmdb is not None else None
    meta: CachedMetadata = entry or {}

    display_title = str(meta.get("title") or title)
    original_title = str(meta.get("original_title") or "")
    overview = str(meta.get("overview") or "")
    year = meta.get("year")
    rating = meta.get("rating")
    genres = [str(genre) for genre in (meta.get("genres") or []) if genre]
    meta_available = bool(meta)
    poster_url = local_file_url(tmdb.poster_file(show)) if tmdb is not None else ""
    backdrop_url = local_file_url(tmdb.backdrop_file(show)) if tmdb is not None else ""

    rating_text = f"{float(rating):.1f}" if isinstance(rating, (int, float)) and rating else ""
    year_text = str(year) if year else ""

    return {
        "catalogRef": show.get("tmdb_ref")
        or (("movie:" if movie else "tv:") + str(meta["tmdb_id"]) if meta.get("tmdb_id") else ""),
        "displayTitle": display_title,
        "originalTitle": original_title,
        "overview": overview,
        "metaAvailable": meta_available,
        "year": int(year) if year else 0,
        "yearText": year_text,
        "hasYear": bool(year_text),
        "rating": float(rating) if isinstance(rating, (int, float)) else 0.0,
        "ratingText": rating_text,
        "hasRating": bool(rating_text),
        "genres": genres,
        "genresText": " · ".join(genres[:2]),
        "posterUrl": poster_url,
        "backdropUrl": backdrop_url,
        "hue": hue_for(show.get("id") or title),
        "initials": initials(display_title),
        "hasPoster": bool(poster_url),
        "hasBackdrop": bool(backdrop_url),
    }


def build_show_view(show: LibraryShow, tmdb: MetadataReader | None) -> ShowView:
    metadata = _show_metadata(show, tmdb)
    seasons, first_playable = _build_seasons(show, tmdb)
    progress = build_progress_model(show)
    actions = _show_actions(show, progress, first_playable)
    movie = show.get("kind") == "movie"
    missing = show.get("missing", False)
    fileless = bool(show.get("fileless"))
    episode_count = int(show.get("episode_count") or len(show.get("episodes") or []))
    season_count = len(seasons)
    return {
        "id": show["id"],
        "folder": show.get("folder") or "",
        "kind": show.get("kind") or "series",
        "missing": missing,
        "fileless": fileless,
        "tmdbRef": show.get("tmdb_ref", ""),
        "watched": bool(show.get("is_watched"))
        if fileless
        else bool(episode_count and show.get("completed_episode_count") == episode_count),
        "personalRating": show.get("personal_rating", 0),
        "playCount": show.get("watch_count", 0),
        "kindLabel": {"movie": tr("Фильм"), "anime": tr("Аниме")}.get(
            show.get("kind") or "series", tr("Сериал")
        ),
        **metadata,
        "episodeCount": episode_count,
        "added": show.get("added", 0),
        "episodeCountText": tr("Без файла")
        if fileless
        else tr("Фильм")
        if movie
        else f"{episode_count} {plural(episode_count, tr('серия'), tr('серии'), tr('серий'))}",
        "seasonCount": season_count,
        "seasonCountText": f"{season_count} {plural(season_count, tr('сезон'), tr('сезона'), tr('сезонов'))}",
        "watchedCount": int(show.get("completed_episode_count") or 0),
        "startedCount": int(show.get("started_count") or 0),
        "hasProgress": progress is not None,
        "updated": float(show.get("updated") or 0),
        "progress": progress,
        "seasons": seasons,
        **actions,
    }
