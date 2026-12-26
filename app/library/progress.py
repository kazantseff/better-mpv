"""Resolve mpv resume files and apply shared progress and watch-completion rules."""

import json
import os
from collections.abc import Mapping
from typing import Any, NamedTuple

import library
from config import parse_float

from .scanner import file_basename, is_season_dir_name, normalize_key, parse_episode_info, season_number, split_dir

class ResumeTarget(NamedTuple):
    path: str
    position: float
    kind: str

def end_threshold(settings: Mapping[str, Any]) -> float:
    return max(0.0, parse_float(settings.get("end_threshold_seconds"), 5.0))

def reached_end(position: float, duration: float, threshold: float) -> bool:
    return duration > 0 and position >= duration - threshold

def completed_watch(position: float, duration: float, threshold: float) -> bool:
    # A generous resume cutoff must not turn a partial play into a full watch.
    return reached_end(position, duration, min(threshold, 5.0, duration * 0.05))

def resume_finished(position: float, duration: float, threshold: float, marked: bool | None) -> bool:
    """A manual mark or the configured cutoff suppresses resume, independently of watch counts."""
    return bool(marked) or reached_end(position, duration, threshold)

def resume_position(episode: Mapping[str, Any] | None, threshold: float) -> float:
    progress = episode.get("progress") if episode else None
    if not progress:
        return 0.0
    position = float(progress.get("position") or 0)
    duration = float(progress.get("duration") or 0)
    return (0.0 if resume_finished(position, duration, threshold, progress.get("finished")) else max(0.0, position))

def _episode_progress(entry: library.PlaybackProgress | None, threshold: float) -> library.PlaybackProgress | None:
    if entry is None:
        return None
    position, duration = entry["position"], entry["duration"]
    percent = min(1.0, max(0.0, position / duration)) if duration > 0 else 0.0
    return library.PlaybackProgress(position=position, duration=duration, updated=entry["updated"],
                                    finished=resume_finished(position, duration, threshold,
                                                             entry["finished"]), percent=round(percent, 4))

def apply_episode_progress(raw: library.ScannedShow, progress: dict[str, library.PlaybackProgress], threshold: float,
                           spoilers: bool, watch_counts: dict[str, int]) -> list[library.Episode]:
    episodes = []
    for index, source in enumerate(raw["episodes"], 1):
        episode = source.copy()
        if spoilers and raw["kind"] != "movie" and not episode["episode"] and not episode["season"]:
            episode["label"] = f"#{index}"
        path = normalize_key(episode["path"])
        episode["watch_count"] = watch_counts.get(path, 0)
        episode["progress"] = _episode_progress(progress.get(path), threshold)
        episodes.append(episode)
    return episodes

def _is_finished(episode: library.Episode) -> bool:
    progress = episode.get("progress")
    return bool(progress and progress["finished"])

def select_active_episode(episodes: list[library.Episode]) -> library.Episode | None:
    # Prefer resumable files, then use the most recent mark as a reference.
    def priority(episode: library.Episode) -> tuple[bool, bool, float, str]:
        progress = episode["progress"]
        assert progress is not None
        return (not episode.get("missing", False), not progress["finished"], progress["updated"], episode["path"])

    return max((episode for episode in episodes if episode.get("progress")), key=priority, default=None)

def find_next_episode(episodes: list[library.Episode], active: library.Episode) -> library.Episode | None:
    index = episodes.index(active)
    wrap = _is_finished(active) or active.get("missing")
    # Bulk marks can leave holes before or after the last finished item.
    stop = index + len(episodes) if wrap else len(episodes)
    for offset in range(index + 1, stop):
        candidate = episodes[offset % len(episodes)]
        if not candidate.get("missing") and (not wrap or not _is_finished(candidate)):
            return candidate
    return None

def calculate_resume_target(active: library.Episode, following: library.Episode | None,
                            threshold: float) -> ResumeTarget:
    if not _is_finished(active):
        if active.get("missing") and following:
            return ResumeTarget(following["path"], 0.0, "start")
        position = resume_position(active, threshold)
        return ResumeTarget(active["path"], position, "continue" if position > 0 else "start")
    if following:
        return ResumeTarget(following["path"], resume_position(following, threshold), "next")
    return ResumeTarget(active["path"], 0.0, "restart")

def build_progress_summary(active: library.Episode, following: library.Episode | None, target: ResumeTarget,
                           completed_episode_count: int) -> library.ProgressSummary:
    mark = active["progress"]
    assert mark is not None
    remaining = 0.0
    if not mark["finished"] and mark["duration"] > 0:
        remaining = max(0.0, mark["duration"] - mark["position"])

    missing = active.get("missing", False)
    return library.ProgressSummary(active_path=active["path"], active_missing=missing, active_episode_id=active["id"],
                                   active_label=active["label"], active_season=active["season"],
                                   position=mark["position"], duration=mark["duration"], percent=mark["percent"],
                                   finished=mark["finished"], updated=mark["updated"],
                                   next_path=following["path"] if following else None,
                                   next_label=following["label"] if following else None, resume_path=target.path,
                                   resume_position=target.position, resume_kind=target.kind, remaining=remaining,
                                   finished_count=completed_episode_count)

def summarize_seasons(source: list[library.Season], with_progress: list[library.Episode]) -> list[library.Season]:
    seasons = {season["season"]: season.copy() for season in source}
    for episode in with_progress:
        season = seasons[episode["season"]]
        mark = episode["progress"]
        assert mark is not None
        if mark["finished"]:
            season["completed_episode_count"] += 1
        elif mark["position"] > 0:
            season["started_count"] += 1
    return [seasons[number] for number in sorted(seasons)]

def apply_progress(raw: library.ScannedShow, progress: dict[str, library.PlaybackProgress], threshold: float,
                   spoilers: bool, watch_counts: dict[str, int]) -> library.LibraryShow:
    episodes = apply_episode_progress(raw, progress, threshold, spoilers, watch_counts)
    with_progress = [episode for episode in episodes if episode.get("progress")]
    playable = [episode for episode in episodes if not episode.get("missing")]
    seasons = summarize_seasons(raw["seasons"], with_progress)
    completed_episode_count = sum(season["completed_episode_count"] for season in seasons)
    started_count = sum(season["started_count"] for season in seasons)
    active = select_active_episode(with_progress)
    progress_summary = None
    if active:
        following = find_next_episode(episodes, active)
        target = calculate_resume_target(active, following, threshold)
        progress_summary = build_progress_summary(active, following, target, completed_episode_count)
    updated = max((mark["updated"] for item in with_progress if (mark := item.get("progress"))), default=0.0)
    can_continue = bool(with_progress and any(not _is_finished(item) for item in playable))
    watches = min((episode["watch_count"] for episode in episodes), default=0)
    return library.LibraryShow(id=raw["id"], folder=raw["folder"], added=raw.get("added", 0), show_dir=raw["show_dir"],
                               root=raw["root"], kind=raw["kind"], missing=raw.get("missing", False),
                               episode_count=raw["episode_count"], available_count=len(playable),
                               can_continue=can_continue, seasons=seasons, episodes=episodes,
                               completed_episode_count=completed_episode_count, watch_count=watches,
                               started_count=started_count, progress=progress_summary, updated=updated,
                               has_progress=progress_summary is not None)

def _read_json_file(path: str | None, *, previous: Any = None) -> Any:
    if not path:
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as handle:
            data = json.load(handle)
            return previous if data is None else data
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError):
        # Keep the last complete snapshot when a write is in progress.
        return previous

def _entry(record: Any) -> library.ResumeEntry | None:
    if not isinstance(record, dict) or not isinstance(record.get("path"), str) or not record["path"]:
        return None
    finished = record.get("finished")
    return library.ResumeEntry(path=record["path"], position=parse_float(record.get("position")),
                               duration=parse_float(record.get("duration")), updated=parse_float(record.get("updated")),
                               finished=finished if isinstance(finished, bool) else None)

def load_progress_entries(settings: dict[str, Any], *, snapshots: dict[str, Any] | None = None) -> library.ResumeFile:
    """Read watch_progress.json with last_watched.json as a legacy fallback."""
    state_file = settings.get("resume_state_file")
    legacy_file = settings.get("resume_legacy_state_file")

    def read(path: str | None) -> Any:
        if not path:
            return None
        previous = snapshots.get(path) if snapshots is not None else None
        data = _read_json_file(path, previous=previous)
        if isinstance(data, dict) and data.get("entries") == []:
            # Lua can serialize an empty table as an array.
            data = dict(data, entries={})
        if data is not None and not (isinstance(data, dict) and
                                     (isinstance(data.get("entries"), dict) or isinstance(data.get("path"), str))):
            return previous
        if snapshots is not None:
            if data is None:
                snapshots.pop(path, None)
            else:
                snapshots[path] = data
        return data

    raw = read(state_file)
    entries: list[library.ResumeEntry] = []
    if raw is not None:
        records = raw.get("entries")
        for record in records.values() if isinstance(records, dict) else [raw]:
            if item := _entry(record):
                entries.append(item)

    legacy_used = False
    if legacy_file and (raw is None or raw.get("legacy_migrated") is not True):
        legacy = _entry(read(legacy_file))
        if legacy and normalize_key(legacy["path"]) not in {normalize_key(e["path"]) for e in entries}:
            entries.append(legacy)
            legacy_used = True

    source = "watch_progress" if raw is not None else ("legacy" if legacy_used else "none")
    return library.ResumeFile(entries=entries, source=source, legacy_used=legacy_used, state_file=state_file,
                              legacy_file=legacy_file)

def _resolve_missing_path(path: str, roots: list[str], by_norm: dict[str, library.IndexedPath],
                          by_basename: dict[str, list[library.IndexedPath]]) -> str | None:
    base = file_basename(path)
    if not base:
        return None

    parent = split_dir(path)
    folder = file_basename(parent)
    in_season = is_season_dir_name(folder)
    show = file_basename(split_dir(parent)) if in_season else folder
    suffix = (show, folder, base) if in_season else (show, base)
    exact = {
        item["path"]
        for root in roots
        if show and (item := by_norm.get(normalize_key(os.path.join(root, *suffix)))) and not item.get("missing")
    }
    if len(exact) == 1:
        return next(iter(exact))

    matches = by_basename.get(base.lower(), [])
    if len(matches) > 1:
        # Never use directory order to decide an ambiguous filename.
        season = season_number(folder) if in_season else None
        matches = [
            item for item in matches
            if (info := parse_episode_info(item["path"]))["title"].lower() == show.lower() and (
                not in_season or info["season"] == season)
        ]
    return matches[0]["path"] if len(matches) == 1 else None

def path_index(raw_shows: list[library.ScannedShow]) -> library.PathIndex:
    by_norm: dict[str, library.IndexedPath] = {}
    by_basename: dict[str, list[library.IndexedPath]] = {}
    for show in raw_shows:
        for episode in show["episodes"]:
            item: library.IndexedPath = {"path": episode["path"], "show_id": show["id"]}
            by_norm[normalize_key(episode["path"])] = item
            # Retained cards accept exact progress only, never a relocated file's progress.
            if episode.get("missing") or show.get("missing"):
                item["missing"] = True
                continue
            by_basename.setdefault(episode["filename"].lower(), []).append(item)

    return library.PathIndex(by_norm, by_basename)

def resolve_all_progress(
        settings: dict[str, Any], raw_shows: list[library.ScannedShow], roots: list[str], *,
        index: library.PathIndex | None = None, snapshots: dict[str, Any] | None = None,
        moved: dict[str, str] | None = None) -> tuple[dict[str, library.PlaybackProgress], library.ProgressReport]:
    progress = load_progress_entries(settings, snapshots=snapshots)
    threshold = end_threshold(settings)
    by_norm, by_basename = index or path_index(raw_shows)
    resolved_map: dict[str, library.PlaybackProgress] = {}
    unresolved = 0
    for entry in progress["entries"]:
        source_path = entry["path"]
        key = normalize_key(source_path)
        actual = source_path if key in by_norm else (moved or {}).get(key)
        if actual is None:
            actual = _resolve_missing_path(source_path, roots, by_norm, by_basename)
        target_key = normalize_key(actual)
        if actual is None or target_key not in by_norm:
            unresolved += 1
            continue
        target = by_norm[target_key]
        position, duration = entry["position"], entry["duration"]
        finished = resume_finished(position, duration, threshold, entry["finished"])
        item = library.PlaybackProgress(path=target["path"], original_path=source_path, position=max(0.0, position),
                                        duration=max(0.0, duration), updated=float(entry["updated"]), finished=finished,
                                        relocated=key != target_key)
        existing = resolved_map.get(target_key)
        # Prefer an exact path over a relocated match at the same timestamp.
        rank = (item["updated"], not item["relocated"])
        if existing is None or rank > (existing["updated"], not existing["relocated"]):
            resolved_map[target_key] = item

    relocated = sum(1 for item in resolved_map.values() if item["relocated"])
    summary = library.ProgressReport(source=progress["source"], legacy_used=progress["legacy_used"],
                                     unresolved=unresolved, state_file=progress["state_file"],
                                     relocated_count=relocated)
    return resolved_map, summary
