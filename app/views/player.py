from typing import Any

from i18n import tr
from library import Episode, LibraryShow
from library.scanner import episode_label, file_basename, is_url, normalize_key, parse_episode_info
from media import PlaybackLink
from metadata import CachedMetadata, MetadataReader
from playback import PlayerState
from views import CurrentFileView, NextEpisodeView, PlayerDisplay, PlayerView, TrackView
from views.formatting import fmt_time, hue_for, initials, lang_label, local_file_url
from views.shows import EMPTY_EPISODE, category_label, episode_fields, episode_title

def _track_view(track: dict[str, Any], index: int) -> TrackView:
    track_type = track.get("type") or "audio"
    lang = track.get("lang") or ""
    external = bool(track.get("external"))
    codec = str(track.get("codec") or "").upper()
    parts = [codec] if codec else []
    if external:
        parts.append(tr("внешняя"))
    if track.get("default"):
        parts.append(tr("по умолчанию"))
    if track.get("forced"):
        parts.append("forced")
    name = track.get("title") or tr("Дорожка {}").format(index + 1)
    note = " · ".join(parts) if parts else (tr("Аудио") if track_type == "audio" else tr("Субтитры"))
    return TrackView(id=track.get("id"), type=track_type, lang=lang, langLabel=lang_label(lang, external, track_type),
                     title=track.get("title") or "", name=name, note=note, selected=bool(track.get("selected")),
                     external=external, default=bool(track.get("default")), forced=bool(track.get("forced")))

def with_position(view: PlayerView, value: Any) -> PlayerView:
    """Reuse tracks and metadata when only the position changes."""
    position = float(value or 0)
    remaining = max(0.0, view["duration"] - position)
    updated = view.copy()
    updated["position"] = position
    updated["positionText"] = fmt_time(position)
    updated["remainingText"] = f"−{fmt_time(remaining)}"
    return updated

SKIP_LABELS = {
    "opening": "Пропустить заставку", "recap": "Пропустить повтор", "ending": "Пропустить титры",
    "preview": "Пропустить анонс"
}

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
    skip_kind = str(raw.get("intro_skip_kind") or "")
    skip_text = tr(SKIP_LABELS.get(skip_kind, "Пропустить")) if skip_active else ""
    subs_selected = any(track["selected"] for track in subtitle_tracks)
    controls = PlayerDisplay(
        playerState="playing" if playing else ("idle" if running else "stopped"), hasCurrent=playing, current=None,
        audioTracks=audio_tracks, subTracks=subtitle_tracks, subsAnySelected=subs_selected,
        subVisibility=bool(raw.get("sub_visibility")), playlistCount=int(raw.get("playlist_count") or 0),
        playlistPos=int(playlist_position) if playlist_position is not None else -1, nextAvailable=False, nextLabel="",
        nextPath="", skipActive=skip_active, skipKind=skip_kind, skipText=skip_text, blurOn=bool(raw.get("vf_active")),
        levelsOn=bool(raw.get("levels")), nightOn=bool(raw.get("af_night")), sleepActive=sleep_active,
        sleepRemaining=sleep_remaining, sleepText=fmt_time(sleep_remaining) if sleep_active else tr("выкл"),
        volumeInt=volume_int, volumeText=f"{volume_int}%", muted=bool(raw.get("mute")) or volume_int <= 0,
        positionText=fmt_time(position), remainingText=f"−{fmt_time(remaining)}", durationText=fmt_time(duration))
    return {
        **raw, **controls, "delay": raw.get("delay", 0), "position": position, "duration": duration,
        "paused": bool(raw.get("paused"))
    }

def _tracks(raw: PlayerState, kind: str) -> list[TrackView]:
    tracks = (track for track in raw.get("tracks") or [] if isinstance(track, dict) and track.get("type") == kind)
    return [_track_view(track, index) for index, track in enumerate(tracks)]

def _next_episode(show: LibraryShow, following: Episode | None,
                  tmdb: MetadataReader | None) -> tuple[NextEpisodeView | None, str]:
    if not following:
        return None, ""
    title = episode_title(tmdb, show, following.get("season"), following.get("episode"))
    code = str(following.get("label") or "")
    item = NextEpisodeView(path=following["path"], label=code, title=title, filename=following["filename"])
    return item, " · ".join(part for part in (code, title) if part)

def _library_file(path: str, filename: str, match: PlaybackLink,
                  tmdb: MetadataReader | None) -> tuple[CurrentFileView, str]:
    show = match["show"]
    episode = match["episode"]
    following = match.get("next")
    meta: CachedMetadata = (tmdb.cached(show) if tmdb is not None else None) or {}
    kind = show.get("kind") or "series"
    category = category_label(kind)
    movie = kind == "movie"
    title = str(meta.get("title") or show["folder"])
    original_title = str(meta.get("original_title") or "")
    raw_year = meta.get("year")
    year_text = ""
    if isinstance(raw_year, (int, float)) and not isinstance(raw_year, bool) and raw_year:
        year_text = str(int(raw_year))
    elif isinstance(raw_year, str) and raw_year.strip().isdigit():
        year_text = raw_year.strip()
    season = int(episode.get("season") or 0)
    number = int(episode.get("episode") or 0)
    fields = episode_fields(tmdb, show, season, number)
    if movie:
        parts = (category, year_text if meta else filename)
    else:
        parts = (episode.get("label") or "", fields["episodeTitle"] or filename)
    subtitle = " · ".join(part for part in parts if part)
    poster_url = local_file_url(tmdb.poster_file(show)) if tmdb is not None else ""
    backdrop_url = local_file_url(tmdb.backdrop_file(show)) if tmdb is not None else ""
    next_info, next_full = _next_episode(show, following, tmdb)
    current = CurrentFileView(path=path, filename=filename, showId=show["id"], showTitle=title, folder=show["folder"],
                              kind=kind, kindLabel=category, label=episode["label"], season=season,
                              episodeNumber=number, inLibrary=True, posterUrl=poster_url, backdropUrl=backdrop_url,
                              hue=hue_for(show["id"]), initials=initials(title), next=next_info, **fields,
                              originalTitle=original_title, yearText=year_text, hasYear=bool(year_text),
                              metaAvailable=bool(meta), subtitle=subtitle)
    return current, next_full

def _external_file(path: str, filename: str, media_title: str | None) -> CurrentFileView:
    label = ""
    season = number = 0
    if is_url(path):
        title = media_title or path
        subtitle = str(filename or path)
    else:
        info = parse_episode_info(path)
        title = info.get("title") or file_basename(info.get("show_dir") or "")
        label = episode_label(info, path)
        season = int(info.get("season") or 0)
        number = int(info.get("episode") or 0)
        subtitle = " · ".join(part for part in (label, str(filename)) if part)
    return CurrentFileView(path=path, filename=filename, showId="", showTitle=title, folder="", kind="series",
                           kindLabel="", label=label, season=season, episodeNumber=number, inLibrary=False,
                           posterUrl="", backdropUrl="", hue=hue_for(path), initials=initials(title), next=None,
                           **EMPTY_EPISODE, originalTitle="", yearText="", hasYear=False, metaAvailable=False,
                           subtitle=subtitle)

def build_player_view(raw: PlayerState, episode_index: dict[str, PlaybackLink],
                      tmdb: MetadataReader | None) -> PlayerView:
    player = _player_controls(raw)
    if not player["hasCurrent"]:
        return player
    path = str(raw["path"])
    filename = raw.get("filename") or file_basename(path)
    match = episode_index.get(normalize_key(path))
    if match:
        current, player["nextLabel"] = _library_file(path, filename, match, tmdb)
        next_info = current["next"]
        player["nextAvailable"] = bool(next_info)
        player["nextPath"] = next_info["path"] if next_info else ""
    else:
        current = _external_file(path, filename, raw.get("media_title"))
    player["current"] = current
    return player
