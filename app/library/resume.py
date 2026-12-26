"""Read mpv resume files and resolve paths without modifying those files."""

from __future__ import annotations

import json
import os
from typing import Any

from config import parse_float

from .models import (
    IndexedPath,
    PathIndex,
    PlaybackProgress,
    ProgressReport,
    ResumeEntry,
    ResumeFile,
    ScannedShow,
)
from .progress import end_threshold, resume_finished
from .scanner import (
    file_basename,
    is_season_dir_name,
    normalize_key,
    parse_episode_info,
    season_number,
    split_dir,
)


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


def _entry(record: Any) -> ResumeEntry | None:
    if not isinstance(record, dict) or not isinstance(record.get("path"), str) or not record["path"]:
        return None
    finished = record.get("finished")
    return ResumeEntry(
        path=record["path"],
        position=parse_float(record.get("position")),
        duration=parse_float(record.get("duration")),
        updated=parse_float(record.get("updated")),
        finished=finished if isinstance(finished, bool) else None,
    )


def load_progress_entries(settings: dict[str, Any], *, snapshots: dict[str, Any] | None = None) -> ResumeFile:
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
        if data is not None and not (
            isinstance(data, dict)
            and (isinstance(data.get("entries"), dict) or isinstance(data.get("path"), str))
        ):
            return previous
        if snapshots is not None:
            if data is None:
                snapshots.pop(path, None)
            else:
                snapshots[path] = data
        return data

    raw = read(state_file)
    entries: list[ResumeEntry] = []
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

    return {
        "entries": entries,
        "source": "watch_progress" if raw is not None else ("legacy" if legacy_used else "none"),
        "legacy_used": legacy_used,
        "state_file": state_file,
        "legacy_file": legacy_file,
    }


def _resolve_missing_path(
    path: str,
    roots: list[str],
    by_norm: dict[str, IndexedPath],
    by_basename: dict[str, list[IndexedPath]],
) -> str | None:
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
        if show
        and (item := by_norm.get(normalize_key(os.path.join(root, *suffix))))
        and not item.get("missing")
    }
    if len(exact) == 1:
        return next(iter(exact))

    matches = by_basename.get(base.lower(), [])
    if len(matches) > 1:
        # Never use directory order to decide an ambiguous filename.
        season = season_number(folder) if in_season else None
        matches = [
            item
            for item in matches
            if (info := parse_episode_info(item["path"]))["title"].lower() == show.lower()
            and (not in_season or info["season"] == season)
        ]
    return matches[0]["path"] if len(matches) == 1 else None


def path_index(raw_shows: list[ScannedShow]) -> PathIndex:
    by_norm: dict[str, IndexedPath] = {}
    by_basename: dict[str, list[IndexedPath]] = {}
    for show in raw_shows:
        for episode in show["episodes"]:
            item: IndexedPath = {"path": episode["path"], "show_id": show["id"]}
            by_norm[normalize_key(episode["path"])] = item
            # Retained cards accept exact progress only, never a relocated file's progress.
            if episode.get("missing") or show.get("missing"):
                item["missing"] = True
                continue
            by_basename.setdefault(episode["filename"].lower(), []).append(item)

    return PathIndex(by_norm, by_basename)


def resolve_all_progress(
    settings: dict[str, Any],
    raw_shows: list[ScannedShow],
    roots: list[str],
    *,
    index: PathIndex | None = None,
    snapshots: dict[str, Any] | None = None,
    moved: dict[str, str] | None = None,
) -> tuple[dict[str, PlaybackProgress], ProgressReport]:
    progress = load_progress_entries(settings, snapshots=snapshots)
    threshold = end_threshold(settings)
    by_norm, by_basename = index or path_index(raw_shows)
    resolved_map: dict[str, PlaybackProgress] = {}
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
        item: PlaybackProgress = {
            "path": target["path"],
            "original_path": source_path,
            "position": max(0.0, position),
            "duration": max(0.0, duration),
            "updated": float(entry["updated"]),
            "finished": resume_finished(position, duration, threshold, entry["finished"]),
            "relocated": key != target_key,
        }
        existing = resolved_map.get(target_key)
        # Prefer an exact path over a relocated match at the same timestamp.
        if existing is None or (item["updated"], not item["relocated"]) > (
            existing["updated"],
            not existing["relocated"],
        ):
            resolved_map[target_key] = item

    summary: ProgressReport = {
        "source": progress["source"],
        "legacy_used": progress["legacy_used"],
        "unresolved": unresolved,
        "state_file": progress["state_file"],
        "relocated_count": sum(1 for resolved in resolved_map.values() if resolved["relocated"]),
    }
    return resolved_map, summary
