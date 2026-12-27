"""Show cards, episode details and progress actions for QML."""

import re
from contextlib import suppress
from datetime import date
from functools import lru_cache
from typing import Any

from i18n import tr
from library import Episode, LibraryShow, ProgressSummary
from metadata import CachedMetadata, MetadataReader
from views import EpisodeFields, EpisodeView, ProgressView, SeasonView, ShowActions, ShowMetadataView, ShowView
from views.formatting import fmt_human, fmt_time, hue_for, initials, local_file_url, plural

EMPTY_EPISODE: EpisodeFields = {
    "hasRating": False, "rating": 0.0, "ratingText": "", "ratingVotes": 0, "ratingSource": "", "stillUrl": "",
    "episodeTitle": ""
}
_CACHE_ERRORS = (AttributeError, OSError, TypeError, ValueError, KeyError)

def episode_title(tmdb: MetadataReader | None, show: LibraryShow, season: int | None, episode: int | None) -> str:
    if tmdb is not None and show:
        with suppress(*_CACHE_ERRORS):
            return str(tmdb.episode_title(show, season, episode) or "")
    return ""

def episode_fields(tmdb: MetadataReader | None, show: LibraryShow, season: int, episode: int) -> EpisodeFields:
    """Keep title, still and rating independent when a cache read fails."""
    fields = EMPTY_EPISODE.copy()
    if tmdb is None or not show:
        return fields
    if show.get("kind") != "movie":
        fields["episodeTitle"] = episode_title(tmdb, show, season, episode)
    with suppress(*_CACHE_ERRORS):
        fields["stillUrl"] = local_file_url(tmdb.still_file(show, season, episode))
    try:
        info = tmdb.episode_rating(show, season, episode)
    except _CACHE_ERRORS:
        return fields
    rating = info.get("rating") if isinstance(info, dict) else None
    if not info or isinstance(rating, bool) or not isinstance(rating, (int, float)) or not 0 < rating <= 10:
        return fields
    fields["rating"] = round(float(rating), 1)
    fields["ratingText"] = f"{fields['rating']:.1f}"
    fields["ratingVotes"] = max(0, int(info.get("votes") or 0))
    fields["ratingSource"] = str(info.get("source") or "TMDB").strip() or "TMDB"
    fields["hasRating"] = True
    return fields

def _percent(value: float | None, *, partial: bool) -> tuple[float, int]:
    """A rounded percentage must never make a partial play look complete."""
    fraction = max(0.0, min(1.0, float(value or 0)))
    return fraction, min(99 if partial else 100, round(fraction * 100))

def build_episode_view(episode: Episode, index: int) -> EpisodeView:
    progress = episode.get("progress")
    number = int(episode.get("episode") or 0)
    finished = bool(progress and progress.get("finished"))
    position = float(progress.get("position") or 0) if progress else 0.0
    duration = float(progress.get("duration") or 0) if progress else 0.0

    partial = not finished and position > 0
    _, percent_int = _percent(progress.get("percent") if progress else None, partial=partial)
    if partial:
        state_label = f"{percent_int}%" if duration > 0 else tr("Начато")
        progress_text = fmt_time(position)
        if duration > 0:
            progress_text += f" / {fmt_time(duration)}"
    else:
        state_label = tr("Просмотрено") if finished else tr("Не начато")
        progress_text = state_label if finished else ""

    season = int(episode.get("season") or 0)
    return EpisodeView(id=episode["id"], path=episode["path"], filename=episode["filename"],
                       playCount=episode.get("watch_count", 0), missing=episode.get("missing", False), season=season,
                       episode=number, label=episode["label"], numberText=f"{number or index + 1:02d}",
                       hasProgress=bool(progress), finished=finished, partial=partial, percentInt=percent_int,
                       state="done" if finished else "partial" if partial else "idle", stateLabel=state_label,
                       buttonLabel=tr("Продолжить") if partial else tr("Смотреть"), actionRestart=not partial,
                       progressPercent=100 if finished else percent_int if partial else 0, progressText=progress_text,
                       green=finished, **EMPTY_EPISODE)

@lru_cache(maxsize=16384)
def quality_labels(name):
    labels = set()
    for match in re.finditer(r"(?<!\d)(2160|1440|1080|720|576|480)(?:[pi]|(?!\d))|(?<![a-z0-9])4k(?![a-z0-9])", name,
                             re.I):
        labels.add((match.group(1) or "2160") + "p")
    return frozenset(labels)

def _build_seasons(show: LibraryShow, tmdb: MetadataReader | None) -> tuple[list[SeasonView], EpisodeView | None]:
    by_season: dict[int, list[EpisodeView]] = {}
    first_playable = None
    for index, episode in enumerate(show.get("episodes") or []):
        view = build_episode_view(episode, index)
        view.update(episode_fields(tmdb, show, view["season"], view["episode"]))
        by_season.setdefault(view["season"], []).append(view)
        if first_playable is None and not view["missing"]:
            first_playable = view
    seasons: list[SeasonView] = []
    for season_info in show.get("seasons") or []:
        season_number = int(season_info.get("season") or 0)
        episodes = by_season.get(season_number, [])
        count = int(season_info.get("episode_count") or len(episodes))
        watched = int(season_info.get("completed_episode_count") or 0)
        seasons.append(
            SeasonView(season=season_number, label=season_info.get("label") or tr("Сезон {}").format(season_number),
                       episodeCount=count, watchedCount=watched, progressText=f"{watched}/{count}", episodes=episodes))

    return seasons, first_playable

def _show_actions(show: LibraryShow, progress: ProgressView | None, first_playable: EpisodeView | None) -> ShowActions:
    movie = show.get("kind") == "movie"
    missing = show.get("missing", False)
    if progress:
        if movie:
            if progress["finished"]:
                progress["primaryLabel"] = tr("Смотреть сначала")
                progress["restartLabel"] = ""
                progress["caption"] = progress["statusLine"] = progress["cardStatus"] = tr("Просмотрено")
            else:
                progress["primaryLabel"] = tr("Продолжить")
                progress["restartLabel"] = tr("Сначала")
                progress["cardStatus"] = tr("{}% фильма").format(progress["percentInt"])
        if missing:
            progress.update({"primaryPath": "", "restartPath": "", "restartLabel": "", "showNext": False})
        actions = ShowActions(primaryLabel=progress["primaryLabel"], primaryPath=progress["primaryPath"],
                              restartLabel=progress["restartLabel"], restartPath=progress["restartPath"])
    else:
        label = first_playable["label"] if first_playable and not movie else ""
        actions = ShowActions(primaryLabel=tr("Смотреть · {}").format(label) if label else tr("Смотреть"),
                              primaryPath=first_playable["path"] if first_playable and not missing else "",
                              restartLabel="", restartPath="")
    if show.get("fileless"):
        actions["primaryLabel"] = ""
    return actions

def category_label(kind: str) -> str:
    return {"movie": tr("Фильм"), "anime": tr("Аниме")}.get(kind, tr("Сериал"))

def _later_episode_aired(show: LibraryShow, meta: CachedMetadata, today: str) -> bool:
    last = meta.get("last_episode_to_air")
    if not last or not last["air_date"] or last["air_date"] > today:
        return False
    # Retained episodes still count as known. Avoid guessing across ambiguous season numbering.
    numbers = [(ep["season"], ep["episode"]) for ep in show["episodes"]]
    if not numbers or any(season <= 0 or episode <= 0 for season, episode in numbers):
        return False
    season, episode = max(numbers)
    aired = last["season_number"], last["episode_number"]
    return (aired[0] == season and aired[1] > episode) or aired == (season + 1, 1)

def _upcoming_label(meta: CachedMetadata, today: str) -> str:
    upcoming = meta.get("next_episode_to_air")
    if upcoming and upcoming["air_date"] >= today:
        return tr("Серия · {}").format(date.fromisoformat(upcoming["air_date"]).strftime("%d.%m.%Y"))
    return tr("Ждём продолжения")

def _series_progress(show: LibraryShow, meta: CachedMetadata, total: int) -> tuple[bool, str]:
    if show.get("fileless"):
        # A manual watch count has no episode number to compare with the last broadcast.
        return False, _upcoming_label(meta, date.today().isoformat()) if meta.get("ongoing") else ""
    local = show.get("episode_count") or len(show.get("episodes") or [])
    progress = show.get("progress")
    if not progress or progress["resume_kind"] != "restart":
        return total > local or bool(meta.get("ongoing")), ""
    today = date.today().isoformat()
    if _later_episode_aired(show, meta, today):
        return True, tr("Есть новые серии")
    if not meta.get("ongoing"):
        # A retained but unwatched episode isn't available to play. Keep completed shows complete after deletion.
        available = show.get("available_count", local)
        if total > available and total > progress["finished_count"]:
            return True, tr("Доступно {} из {} серий").format(available, total)
        return False, ""
    return True, _upcoming_label(meta, today)

def _show_metadata(show: LibraryShow, tmdb: MetadataReader | None) -> ShowMetadataView:
    movie = show.get("kind") == "movie"
    title = show.get("folder") or ""
    entry = tmdb.cached(show) if tmdb is not None else None
    meta: CachedMetadata = entry or {}

    display_title = str(meta.get("title") or title)
    original_title = str(meta.get("original_title") or "")
    overview = str(meta.get("overview") or "")
    year = meta.get("year")
    if not year and show.get("fileless"):
        # The entry editor saves the selected release year even before the first metadata download.
        if match := re.search(r"\s\(((?:18|19|20|21)\d{2})\)$", title):
            year = int(match[1])
    rating = meta.get("rating")
    genres = [str(genre) for genre in (meta.get("genres") or []) if genre]
    meta_available = bool(meta)
    poster_url = local_file_url(tmdb.poster_file(show)) if tmdb is not None else ""
    backdrop_url = local_file_url(tmdb.backdrop_file(show)) if tmdb is not None else ""

    rating_text = f"{float(rating):.1f}" if isinstance(rating, (int, float)) and rating else ""
    year_text = str(year) if year else ""

    ref = show.get("tmdb_ref") or ""
    if not ref and meta.get("tmdb_id"):
        ref = ("movie:" if movie else "tv:") + str(meta["tmdb_id"])
    series = not movie and not ref.startswith("movie:")
    total = (meta.get("episodes") or 0) if series else 0
    more, release = _series_progress(show, meta, total) if series else (False, "")
    return ShowMetadataView(catalogRef=ref, displayTitle=display_title, originalTitle=original_title, overview=overview,
                            seriesTotal=total, moreEpisodes=more, releaseLabel=release, metaAvailable=meta_available,
                            year=int(year) if year else 0, yearText=year_text, hasYear=bool(year_text),
                            rating=float(rating) if isinstance(rating, (int, float)) else 0.0, ratingText=rating_text,
                            hasRating=bool(rating_text), genres=genres, genresText=" · ".join(genres[:2]),
                            posterUrl=poster_url, backdropUrl=backdrop_url, hue=hue_for(show.get("id") or title),
                            initials=initials(display_title), hasPoster=bool(poster_url),
                            hasBackdrop=bool(backdrop_url))

def build_show_view(show: LibraryShow, tmdb: MetadataReader | None) -> ShowView:
    metadata = _show_metadata(show, tmdb)
    seasons, first_playable = _build_seasons(show, tmdb)
    progress = build_progress_model(show, metadata)
    actions = _show_actions(show, progress, first_playable)
    movie = show.get("kind") == "movie"
    missing = show.get("missing", False)
    fileless = bool(show.get("fileless"))
    episode_count = int(show.get("episode_count") or len(show.get("episodes") or []))
    season_count = len(seasons)
    completed = show.get("completed_episode_count")
    watched = bool(episode_count and completed == episode_count and not metadata["moreEpisodes"])
    play_count = 0 if metadata["moreEpisodes"] else show.get("watch_count", 0)
    episodes_text = f"{episode_count} {plural(episode_count, tr('серия'), tr('серии'), tr('серий'))}"
    seasons_text = f"{season_count} {plural(season_count, tr('сезон'), tr('сезона'), tr('сезонов'))}"
    kind = show.get("kind") or "series"
    return ShowView(id=show["id"], folder=show.get("folder") or "", kind=kind, missing=missing, fileless=fileless,
                    tmdbRef=show.get("tmdb_ref", ""), watched=bool(show.get("is_watched")) if fileless else watched,
                    personalRating=show.get("personal_rating", 0), playCount=play_count, kindLabel=category_label(kind),
                    **metadata, episodeCount=episode_count, added=show.get("added", 0),
                    episodeCountText=tr("Без файла") if fileless else tr("Фильм") if movie else episodes_text,
                    seasonCount=season_count, seasonCountText=seasons_text, watchedCount=int(completed or 0),
                    startedCount=int(show.get("started_count") or 0), hasProgress=progress is not None,
                    updated=float(show.get("updated") or 0), progress=progress, seasons=seasons, **actions)

def _episode_by_path(show: LibraryShow, path: Any) -> Episode | None:
    if not path:
        return None
    for episode in show.get("episodes") or []:
        if episode.get("path") == path:
            return episode
    return None

def _continue_action(model: ProgressView) -> None:
    label = model["activeLabel"]
    position, duration = model["position"], model["duration"]
    remaining = model["remaining"]
    percent = model["percentInt"]
    caption = tr("{} из {}").format(fmt_time(position), fmt_time(duration))
    status = (tr("Осталось {} · {} из {}").format(fmt_human(remaining), fmt_time(position), fmt_time(duration))
              if remaining else caption)
    card = f"{label} · {percent}%" if position > 0 else tr("{} · не начато").format(label)
    if duration <= 0:
        caption = fmt_time(position)
        status = tr("Продолжить с {}").format(caption)
        card = f"{label} · {caption}"
    model.update({
        "primaryKind": "continue",
        "shortPrimary": tr("Продолжить"),
        "primaryLabel": tr("Продолжить · {}").format(label),
        "percentBar": percent,
        "caption": caption,
        "remainingSeconds": remaining,
        "statusLine": status,
        "cardStatus": card,
        "showNext": bool(model["nextPath"]),
        "restartLabel": tr("Начать сначала"),
        "restartPath": model["activePath"],
    })

def _next_action(model: ProgressView, following: Episode | None, missing: bool) -> None:
    label, target = model["activeLabel"], model["nextLabel"]
    summary = tr("{} досмотрена · далее {}").format(label, target)
    model.update({
        "primaryKind": "next",
        "shortPrimary": tr("Следующая серия"),
        "primaryLabel": tr("Следующая серия · {}").format(target),
        "primaryPath": model["resumePath"] or (following["path"] if following else model["activePath"]),
        "percentBar": 100,
        "barGreen": True,
        "caption": summary,
        "statusLine": summary,
        "cardStatus": summary,
    })
    if not missing:
        model.update({"restartLabel": tr("Пересмотреть {}").format(label), "restartPath": model["activePath"]})
    progress = following.get("progress") if following else None
    if not following or not progress or progress.get("finished"):
        return
    position = float(progress.get("position") or 0)
    if position <= 0:
        return
    duration = float(progress.get("duration") or 0)
    remaining = max(0.0, duration - position)
    _, percent = _percent(progress.get("percent"), partial=True)
    model.update({
        "primaryLabel": tr("Продолжить · {}").format(target),
        "primaryPath": following["path"],
        "percentBar": percent,
        "barGreen": False,
        "caption": tr("{} из {}").format(fmt_time(position), fmt_time(duration)),
        "remainingSeconds": remaining,
        "statusLine": tr("{} досмотрена · осталось {}").format(label, fmt_human(remaining)),
    })

def _apply_action(model: ProgressView, show: LibraryShow, missing: bool, metadata: ShowMetadataView | None) -> None:
    kind = model["resumeKind"]
    label = model["activeLabel"]
    if kind == "continue":
        _continue_action(model)
    elif kind == "next":
        _next_action(model, _episode_by_path(show, model["nextPath"]), missing)
    elif kind == "restart":
        model.update({
            "primaryKind": "restart",
            "shortPrimary": tr("Сначала"),
            "primaryLabel": tr("Смотреть сначала · {}").format(label),
        })
        if metadata and metadata["moreEpisodes"]:
            # Keep replay available, but don't show 100% when the final total is unknown.
            completed, total = model["finishedCount"], metadata["seriesTotal"]
            model["caption"] = model["statusLine"] = model["cardStatus"] = metadata["releaseLabel"]
            if total > completed:
                model["remainingLabel"] = f"{completed}/{total}"
                model["percentBar"] = min(99, round(100 * completed / total))
            return
        status = tr("{} досмотрена · финал").format(label)
        model.update({
            "percentBar": 100,
            "barGreen": True,
            "caption": tr("{} досмотрена · это последняя серия").format(label),
            "statusLine": status,
            "cardStatus": status,
        })
    elif missing and _episode_by_path(show, model["nextPath"]):
        target = model["nextLabel"]
        status = tr("{} · не начато").format(target)
        model.update({"primaryLabel": tr("Смотреть · {}").format(target), "statusLine": status, "cardStatus": status})
    if model["finished"] and kind not in ("next", "restart"):
        model.update({"barGreen": True, "percentBar": 100})
    if model["remainingSeconds"] > 0:
        model["remainingLabel"] = tr("осталось {}").format(fmt_human(model["remainingSeconds"]))
    elif kind == "continue" and model["duration"] <= 0:
        model["remainingLabel"] = tr("Длительность неизвестна")
    else:
        model["remainingLabel"] = f"{model['percentBar']}%"

def _progress_fields(progress: ProgressSummary) -> ProgressView:
    active_label = progress["active_label"]
    position = float(progress.get("position") or 0)
    duration = float(progress.get("duration") or 0)
    remaining = max(0.0, float(progress.get("remaining") or 0))
    finished = bool(progress.get("finished"))
    percent, percent_int = _percent(progress.get("percent"), partial=not finished)

    resume_at = float(progress.get("resume_position") or 0)
    return ProgressView(
        activePath=progress["active_path"], activeLabel=active_label, activeSeason=progress.get("active_season") or 0,
        position=position, duration=duration, percent=percent, percentInt=percent_int, finished=finished,
        finishedCount=int(progress.get("finished_count") or 0), remaining=remaining, remainingLabel="",
        remainingSeconds=0.0, resumeKind=progress["resume_kind"], resumePath=progress["resume_path"],
        resumePosition=resume_at, nextPath=progress.get("next_path") or "", nextLabel=progress.get("next_label") or "",
        primaryKind="start", primaryLabel=tr("Смотреть · {}").format(active_label), primaryPath=progress["resume_path"]
        or progress["active_path"] or "", shortPrimary=tr("Смотреть"),
        statusLine=tr("Не начато · {}").format(active_label), cardStatus=tr("{} · не начато").format(active_label),
        caption=tr("Серия ещё не начата"), percentBar=0, barGreen=False, showNext=False, restartLabel="",
        restartPath="", positionText=fmt_time(position), durationText=fmt_time(duration))

def build_progress_model(show: LibraryShow, metadata: ShowMetadataView | None = None) -> ProgressView | None:
    progress = show.get("progress")
    if not progress:
        return None
    model = _progress_fields(progress)
    _apply_action(model, show, bool(progress.get("active_missing")), metadata)
    return model
