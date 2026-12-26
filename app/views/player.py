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


def _track_view(track: dict[str, Any], index: int) -> dict[str, Any]:
    ttype = track.get("type") or "audio"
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
        "type": ttype,
        "lang": lang,
        "langLabel": lang_label(lang, external, ttype),
        "title": track.get("title") or "",
        "name": name,
        "note": " · ".join(parts) if parts else (tr("Аудио") if ttype == "audio" else tr("Субтитры")),
        "selected": bool(track.get("selected")),
        "external": external,
        "default": bool(track.get("default")),
        "forced": bool(track.get("forced")),
    }


def with_position(view: dict[str, Any], value: Any) -> dict[str, Any]:
    """Reuse tracks and metadata when only the position changes."""
    position = float(value or 0)
    remaining = max(0.0, view["duration"] - position)
    return dict(
        view, position=position, positionText=fmt_time(position), remainingText=f"−{fmt_time(remaining)}"
    )


def _player_controls(raw: PlayerState) -> dict[str, Any]:
    player: dict[str, Any] = dict(raw)
    running = bool(raw.get("running"))
    idle = bool(raw.get("idle"))
    path = str(raw.get("path") or "")
    playing = running and not idle and bool(path)
    player["playerState"] = "playing" if playing else ("idle" if running else "stopped")
    player["hasCurrent"] = playing
    player["current"] = None
    player["audioTracks"] = []
    player["subTracks"] = []
    player["subsAnySelected"] = False
    player["nextAvailable"] = False
    player["nextLabel"] = ""
    player["nextPath"] = ""
    player["skipActive"] = bool(raw.get("intro_skip_active"))
    player["skipKind"] = str(raw.get("intro_skip_kind") or "")
    player["skipText"] = (
        tr("Найден фрагмент: {} — пропустить?").format(kind_label(raw.get("intro_skip_kind")))
        if raw.get("intro_skip_active")
        else ""
    )
    player["blurOn"] = bool(raw.get("vf_active"))
    player["levelsOn"] = bool(raw.get("levels"))
    player["delay"] = raw.get("delay", 0)
    player["nightOn"] = bool(raw.get("af_night"))
    player["sleepActive"] = bool(raw.get("sleep_active"))
    player["sleepRemaining"] = int(raw.get("sleep_remaining") or 0)
    player["sleepText"] = fmt_time(raw.get("sleep_remaining") or 0) if raw.get("sleep_active") else tr("выкл")
    volume = max(0.0, float(raw.get("volume") or 0.0))
    volume_int = int(round(volume))
    player["volumeInt"] = volume_int
    player["volumeText"] = f"{volume_int}%"
    player["muted"] = bool(raw.get("mute")) or volume_int <= 0
    player["position"] = float(raw.get("position") or 0.0)
    player["duration"] = float(raw.get("duration") or 0.0)
    player["positionText"] = fmt_time(player["position"])
    remaining = max(0.0, player["duration"] - player["position"])
    player["remainingText"] = f"−{fmt_time(remaining)}"
    player["durationText"] = fmt_time(player["duration"])
    player["paused"] = bool(raw.get("paused"))

    return player


def _set_tracks(player: dict[str, Any], raw: PlayerState) -> None:
    raw_tracks = raw.get("tracks") or []
    audio_raw = [t for t in raw_tracks if isinstance(t, dict) and t.get("type") == "audio"]
    sub_raw = [t for t in raw_tracks if isinstance(t, dict) and t.get("type") == "sub"]
    player["audioTracks"] = [_track_view(t, i) for i, t in enumerate(audio_raw)]
    player["subTracks"] = [_track_view(t, i) for i, t in enumerate(sub_raw)]
    player["subsAnySelected"] = any(t["selected"] for t in player["subTracks"])
    player["subVisibility"] = bool(raw.get("sub_visibility"))
    player["playlistCount"] = int(raw.get("playlist_count") or 0)
    playlist_position = raw.get("playlist_pos")
    player["playlistPos"] = int(playlist_position) if playlist_position is not None else -1


def _current_file(raw: PlayerState, path: str) -> dict[str, Any]:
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
    show: LibraryShow, following: Episode | None, tmdb: Any
) -> tuple[dict[str, Any] | None, str]:
    next_info = None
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


def _library_details(current: dict[str, Any], match: PlaybackLink, tmdb: Any) -> str:
    show = match["show"]
    episode = match["episode"]
    following = match.get("next")
    entry = tmdb.cached(show) if tmdb is not None else None
    meta = entry or {}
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
        subtitle = " · ".join(p for p in parts if p)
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


def _external_file(current: dict[str, Any], raw: PlayerState, path: str) -> None:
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
                "subtitle": " · ".join(p for p in (label, filename) if p),
            }
        )
    else:
        title = raw.get("media_title") or path
        subtitle = str(raw.get("filename") or current["filename"] or path)
        current.update({"showTitle": title, "initials": initials(title), "subtitle": subtitle})


def build_player_view(raw: PlayerState, episode_index: dict[str, PlaybackLink], tmdb: Any) -> dict[str, Any]:
    player = _player_controls(raw)
    _set_tracks(player, raw)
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
