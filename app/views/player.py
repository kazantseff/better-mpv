from __future__ import annotations

from typing import Any

from i18n import tr
from library.index import PlaybackLink
from library.models import Episode, LibraryShow
from media import (
    episode_label,
    file_basename,
    is_url,
    parse_episode_info,
)
from metadata.models import CachedMetadata
from playback.state import PlayerState
from views.episodes import (
    _episode_rating_fields,
    _episode_still_url,
    _episode_title,
)
from views.formatting import (
    fmt_time,
    hue_for,
    initials,
    kind_label,
    lang_label,
    local_file_url,
)
from views.metadata import MetadataReader
from views.models import CurrentFileView, NextEpisodeView, PlayerView, TrackView


def _track_view(track: dict[str, Any], index: int) -> TrackView:
    track_type = track.get("type") or "audio"
    lang = track.get("lang") or ""
    external = bool(track.get("external"))
    codec = str(track.get("codec") or "").upper()
    parts = []
    if codec:
        parts.append(codec)
    if external:
        parts.append(tr("внешняя"))
    if track.get("default"):
        parts.append(tr("по умолчанию"))
    if track.get("forced"):
        parts.append("forced")
    name = track.get("title") or tr("Дорожка {}").format(index + 1)
    return {
        "id": track.get("id"),
        "type": track_type,
        "lang": lang,
        "langLabel": lang_label(lang, external, track_type),
        "title": track.get("title") or "",
        "name": name,
        "note": " · ".join(parts) if parts else (tr("Аудио") if track_type == "audio" else tr("Субтитры")),
        "selected": bool(track.get("selected")),
        "external": external,
        "default": bool(track.get("default")),
        "forced": bool(track.get("forced")),
    }


def with_position(view: PlayerView, value: Any) -> PlayerView:
    """Reuse tracks and metadata when only the position changes."""
    position = float(value or 0)
    remaining = max(0.0, view["duration"] - position)
    updated = view.copy()
    updated["position"] = position
    updated["positionText"] = fmt_time(position)
    updated["remainingText"] = f"−{fmt_time(remaining)}"
    return updated


def _player_controls(raw: PlayerState) -> PlayerView:
    running = bool(raw.get("running"))
    idle = bool(raw.get("idle"))
    path = str(raw.get("path") or "")
    playing = running and not idle and bool(path)
    audio_tracks = _tracks(raw, "audio")
    subtitle_tracks = _tracks(raw, "sub")
    playlist_position = raw.get("playlist_pos")
    skip_active = bool(raw.get("intro_skip_active"))
    sleep_active = bool(raw.get("sleep_active"))
    sleep_remaining = int(raw.get("sleep_remaining") or 0)
    position = float(raw.get("position") or 0.0)
    duration = float(raw.get("duration") or 0.0)
    remaining = max(0.0, duration - position)
    volume = max(0.0, float(raw.get("volume") or 0.0))
    volume_int = int(round(volume))
    return {
        **raw,
        "playerState": "playing" if playing else ("idle" if running else "stopped"),
        "hasCurrent": playing,
        "current": None,
        "audioTracks": audio_tracks,
        "subTracks": subtitle_tracks,
        "subsAnySelected": any(track["selected"] for track in subtitle_tracks),
        "subVisibility": bool(raw.get("sub_visibility")),
        "playlistCount": int(raw.get("playlist_count") or 0),
        "playlistPos": int(playlist_position) if playlist_position is not None else -1,
        "nextAvailable": False,
        "nextLabel": "",
        "nextPath": "",
        "skipActive": skip_active,
        "skipKind": str(raw.get("intro_skip_kind") or ""),
        "skipText": tr("Найден фрагмент: {} — пропустить?").format(kind_label(raw.get("intro_skip_kind")))
        if skip_active
        else "",
        "blurOn": bool(raw.get("vf_active")),
        "levelsOn": bool(raw.get("levels")),
        "delay": raw.get("delay", 0),
        "nightOn": bool(raw.get("af_night")),
        "sleepActive": sleep_active,
        "sleepRemaining": sleep_remaining,
        "sleepText": fmt_time(sleep_remaining) if sleep_active else tr("выкл"),
        "volumeInt": volume_int,
        "volumeText": f"{volume_int}%",
        "muted": bool(raw.get("mute")) or volume_int <= 0,
        "position": position,
        "duration": duration,
        "positionText": fmt_time(position),
        "remainingText": f"−{fmt_time(remaining)}",
        "durationText": fmt_time(duration),
        "paused": bool(raw.get("paused")),
    }


def _tracks(raw: PlayerState, kind: str) -> list[TrackView]:
    tracks = (
        track for track in raw.get("tracks") or [] if isinstance(track, dict) and track.get("type") == kind
    )
    return [_track_view(track, index) for index, track in enumerate(tracks)]


def _current_file(raw: PlayerState, path: str) -> CurrentFileView:
    return {
        "path": path,
        "filename": raw.get("filename") or file_basename(path),
        "showId": "",
        "showTitle": "",
        "folder": "",
        "kind": "series",
        "kindLabel": "",
        "label": "",
        "season": 0,
        "episodeNumber": 0,
        "inLibrary": False,
        "posterUrl": "",
        "backdropUrl": "",
        "hue": hue_for(path),
        "initials": "",
        "next": None,
        "hasRating": False,
        "rating": 0.0,
        "ratingText": "",
        "ratingVotes": 0,
        "ratingSource": "",
        "stillUrl": "",
        "episodeTitle": "",
        "originalTitle": "",
        "yearText": "",
        "hasYear": False,
        "metaAvailable": False,
        "subtitle": "",
    }


def _next_episode(
    show: LibraryShow, following: Episode | None, tmdb: MetadataReader | None
) -> tuple[NextEpisodeView | None, str]:
    next_info: NextEpisodeView | None = None
    next_full = ""
    if following:
        next_title = _episode_title(tmdb, show, following.get("season"), following.get("episode"))
        next_code = str(following.get("label") or "")
        next_full = f"{next_code} · {next_title}" if next_title and next_code else (next_title or next_code)
        next_info = {
            "path": following["path"],
            "label": next_code,
            "title": next_title,
            "filename": following["filename"],
        }
    return next_info, next_full


def _library_details(current: CurrentFileView, match: PlaybackLink, tmdb: MetadataReader | None) -> str:
    show = match["show"]
    episode = match["episode"]
    following = match.get("next")
    entry = tmdb.cached(show) if tmdb is not None else None
    meta: CachedMetadata = entry or {}
    kind = show.get("kind") or "series"
    category_label = {"movie": tr("Фильм"), "anime": tr("Аниме")}.get(kind, tr("Сериал"))
    movie = kind == "movie"
    title = str(meta.get("title") or show["folder"])
    original_title = str(meta.get("original_title") or "") if entry else ""
    raw_year = meta.get("year") if entry else None
    year_text = ""
    if isinstance(raw_year, (int, float)) and not isinstance(raw_year, bool) and raw_year:
        year_text = str(int(raw_year))
    elif isinstance(raw_year, str) and raw_year.strip().isdigit():
        year_text = raw_year.strip()
    filename = str(current["filename"])
    episode_title = "" if movie else _episode_title(tmdb, show, episode.get("season"), episode.get("episode"))
    if movie:
        if entry:
            subtitle = f"{category_label} · {year_text}" if year_text else category_label
        else:
            subtitle = f"{category_label} · {filename}" if filename else category_label
    else:
        parts = [str(episode.get("label") or "")]
        if episode_title:
            parts.append(episode_title)
        elif filename:
            parts.append(filename)
        subtitle = " · ".join(part for part in parts if part)
    poster_url = local_file_url(tmdb.poster_file(show)) if tmdb is not None else ""
    backdrop_url = local_file_url(tmdb.backdrop_file(show)) if tmdb is not None else ""
    next_info, next_full = _next_episode(show, following, tmdb)
    current.update(
        {
            "showId": show["id"],
            "showTitle": title,
            "folder": show["folder"],
            "kind": kind,
            "kindLabel": category_label,
            "label": episode["label"],
            "season": int(episode.get("season") or 0),
            "episodeNumber": int(episode.get("episode") or 0),
            "inLibrary": True,
            "posterUrl": poster_url,
            "backdropUrl": backdrop_url,
            "hue": hue_for(show["id"]),
            "initials": initials(title),
            "next": next_info,
            "episodeTitle": episode_title,
            "originalTitle": original_title,
            "yearText": year_text,
            "hasYear": bool(year_text),
            "metaAvailable": bool(entry),
            "subtitle": subtitle,
        }
    )
    current.update(
        _episode_rating_fields(
            tmdb,
            show,
            int(episode.get("season") or 0),
            int(episode.get("episode") or 0),
        )
    )
    current["stillUrl"] = _episode_still_url(
        tmdb,
        show,
        int(episode.get("season") or 0),
        int(episode.get("episode") or 0),
    )
    return next_full


def _external_file(current: CurrentFileView, raw: PlayerState, path: str) -> None:
    if not is_url(path):
        info = parse_episode_info(path)
        title = info.get("title") or file_basename(info.get("show_dir") or "")
        label = episode_label(info, path)
        filename = str(raw.get("filename") or file_basename(path))
        current.update(
            {
                "showTitle": title,
                "label": label,
                "season": int(info.get("season") or 0),
                "episodeNumber": int(info.get("episode") or 0),
                "initials": initials(title),
                "subtitle": " · ".join(part for part in (label, filename) if part),
            }
        )
    else:
        title = raw.get("media_title") or path
        subtitle = str(raw.get("filename") or current["filename"] or path)
        current.update({"showTitle": title, "initials": initials(title), "subtitle": subtitle})


def build_player_view(
    raw: PlayerState, episode_index: dict[str, PlaybackLink], tmdb: MetadataReader | None
) -> PlayerView:
    player = _player_controls(raw)
    if not player["hasCurrent"]:
        return player
    path = str(raw["path"])
    current = _current_file(raw, path)
    key = path.replace("\\", "/").lower()
    match = episode_index.get(key)
    if match:
        player["nextLabel"] = _library_details(current, match, tmdb)
        next_info = current["next"]
        player["nextAvailable"] = bool(next_info)
        player["nextPath"] = next_info["path"] if next_info else ""
    else:
        _external_file(current, raw, path)
    player["current"] = current
    return player
