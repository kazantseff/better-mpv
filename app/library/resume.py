"""Read mpv resume files and resolve paths without modifying those files."""

from __future__ import annotations

import json
import os
from typing import Any

from config import parse_float

from .models import ProgressReport, ScannedShow
from .progress import end_threshold, reached_end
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


def _make_entry(
    path: str, position: Any, duration: Any, updated: Any, finished: Any = None
) -> dict[str, Any]:
    pos = parse_float(position)
    dur = parse_float(duration)
    return {
        "path": str(path),
        "position": pos,
        "duration": dur,
        "updated": parse_float(updated),
        "finished": finished if isinstance(finished, bool) else None,
    }


def load_progress_entries(
    settings: dict[str, Any], *, snapshots: dict[str, Any] | None = None
) -> dict[str, Any]:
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
        if snapshots is None:
            return data
        if data is None:
            snapshots.pop(path, None)
        elif isinstance(data, dict) and (
            isinstance(data.get("entries"), dict) or isinstance(data.get("path"), str)
        ):
            snapshots[path] = data
        else:
            return snapshots.get(path)
        return data

    raw = read(state_file)

    entries: list[dict[str, Any]] = []
    legacy_used = False
    has_state = isinstance(raw, dict) and (
        isinstance(raw.get("entries"), dict) or isinstance(raw.get("path"), str)
    )

    if has_state and isinstance(raw, dict):
        if isinstance(raw.get("entries"), dict):
            for key, item in raw["entries"].items():
                if isinstance(item, dict) and isinstance(item.get("path"), str) and item["path"]:
                    entries.append(
                        _make_entry(
                            item["path"],
                            item.get("position"),
                            item.get("duration"),
                            item.get("updated"),
                            item.get("finished"),
                        )
                    )
        elif isinstance(raw.get("path"), str) and raw["path"]:
            entries.append(
                _make_entry(
                    raw["path"],
                    raw.get("position"),
                    raw.get("duration"),
                    raw.get("updated"),
                    raw.get("finished"),
                )
            )

        if legacy_file and raw.get("legacy_migrated") is not True:
            legacy = read(legacy_file)
            if isinstance(legacy, dict) and isinstance(legacy.get("path"), str) and legacy["path"]:
                known = {normalize_key(e["path"]) for e in entries}
                if normalize_key(legacy["path"]) not in known:
                    entries.append(
                        _make_entry(
                            legacy["path"],
                            legacy.get("position"),
                            legacy.get("duration"),
                            legacy.get("updated"),
                            legacy.get("finished"),
                        )
                    )
                    legacy_used = True
    elif legacy_file:
        legacy = read(legacy_file)
        if isinstance(legacy, dict) and isinstance(legacy.get("path"), str) and legacy["path"]:
            entries.append(
                _make_entry(
                    legacy["path"],
                    legacy.get("position"),
                    legacy.get("duration"),
                    legacy.get("updated"),
                    legacy.get("finished"),
                )
            )
            legacy_used = True

    return {
        "entries": entries,
        "source": "watch_progress" if has_state else ("legacy" if legacy_used else "none"),
        "legacy_used": legacy_used,
        "state_file": state_file,
        "legacy_file": legacy_file,
    }


def _resolve_missing_path(
    path: str,
    roots: list[str],
    by_norm: dict[str, dict[str, Any]],
    by_basename: dict[str, list[dict[str, Any]]],
) -> str | None:
    base = file_basename(path)
    if not base:
        return None

    parent = split_dir(path)
    parent_name = file_basename(parent)
    season_comp: str | None = None
    show_comp = parent_name
    if parent_name and is_season_dir_name(parent_name):
        season_comp = parent_name
        show_comp = file_basename(split_dir(parent))

    candidates: list[str] = []
    for root in roots:
        if show_comp:
            if season_comp:
                candidates.append(os.path.join(root, show_comp, season_comp, base))
            else:
                candidates.append(os.path.join(root, show_comp, base))

    exact = {
        hit["path"]
        for candidate in candidates
        if (hit := by_norm.get(normalize_key(candidate))) and not hit.get("missing")
    }
    if len(exact) == 1:
        return next(iter(exact))

    matches = by_basename.get(base.lower()) or []
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]["path"]

    # Break filename ties with the season and show directories.
    matching_show = [
        item for item in matches if parse_episode_info(item["path"])["title"].lower() == show_comp.lower()
    ]
    if season_comp:
        same_season = [
            item
            for item in matching_show
            if parse_episode_info(item["path"])["season"] == season_number(season_comp)
        ]
        if len(same_season) == 1:
            return same_season[0]["path"]
        return None
    if len(matching_show) == 1:
        return matching_show[0]["path"]
    # Directory order cannot identify the correct file for an ambiguous match.
    return None


def path_index(raw_shows: list[ScannedShow]) -> tuple[dict, dict]:
    by_norm: dict[str, dict[str, Any]] = {}
    by_basename: dict[str, list[dict[str, Any]]] = {}
    for show in raw_shows:
        for ep in show["episodes"]:
            item: dict[str, Any] = {"path": ep["path"], "show_id": show["id"]}
            by_norm[normalize_key(ep["path"])] = item
            # Retained cards accept exact progress only, never a relocated file's progress.
            if ep.get("missing") or show.get("missing"):
                item["missing"] = True
                continue
            by_basename.setdefault(ep["filename"].lower(), []).append(item)

    return by_norm, by_basename


def resolve_all_progress(
    settings: dict[str, Any],
    raw_shows: list[ScannedShow],
    roots: list[str],
    *,
    index: tuple[dict, dict] | None = None,
    snapshots: dict[str, Any] | None = None,
    moved=None,
) -> tuple[dict[str, dict[str, Any]], ProgressReport]:
    progress = load_progress_entries(settings, snapshots=snapshots)
    threshold = end_threshold(settings)
    by_norm, by_basename = index or path_index(raw_shows)
    resolved_map: dict[str, dict[str, Any]] = {}
    unresolved = 0
    for entry in progress["entries"]:
        source_path = entry["path"]
        key = normalize_key(source_path)
        actual = source_path if key in by_norm else (moved or {}).get(key)
        if actual is None:
            actual = _resolve_missing_path(source_path, roots, by_norm, by_basename)
        if actual is None or normalize_key(actual) not in by_norm:
            unresolved += 1
            continue
        target = by_norm[normalize_key(actual)]
        pos = float(entry["position"])
        dur = float(entry["duration"])
        finished = entry["finished"] if entry["finished"] is not None else False
        if not finished and reached_end(pos, dur, threshold):
            finished = True
        item = {
            "path": target["path"],
            "original_path": source_path,
            "position": max(0.0, pos),
            "duration": max(0.0, dur),
            "updated": float(entry["updated"]),
            "finished": bool(finished),
            "relocated": normalize_key(source_path) != normalize_key(target["path"]),
        }
        existing = resolved_map.get(normalize_key(target["path"]))
        # Prefer an exact path over a relocated match at the same timestamp.
        if existing is None or (item["updated"], not item["relocated"]) > (
            existing["updated"],
            not existing["relocated"],
        ):
            resolved_map[normalize_key(target["path"])] = item

    summary: ProgressReport = {
        "source": progress["source"],
        "legacy_used": progress["legacy_used"],
        "unresolved": unresolved,
        "state_file": progress["state_file"],
        "relocated_count": sum(1 for e in resolved_map.values() if e["relocated"]),
    }
    return resolved_map, summary
