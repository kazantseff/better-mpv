"""Public media API and intro skip cache management."""

from __future__ import annotations

import os
import re
from typing import Any

from config import load_settings, parse_float, parse_int
from i18n import tr
from library.catalog import MediaLibrary as MediaLibrary
from library.progress import end_threshold as end_threshold
from library.resume import _read_json_file
from library.resume import load_progress_entries as load_progress_entries
from library.scanner import _ordinal
from library.scanner import episode_id_for as episode_id_for
from library.scanner import episode_label as episode_label
from library.scanner import file_basename as file_basename
from library.scanner import file_ext as file_ext
from library.scanner import is_extra_file as is_extra_file
from library.scanner import is_season_dir_name as is_season_dir_name
from library.scanner import is_url as is_url
from library.scanner import is_video_path as is_video_path
from library.scanner import library_kind as library_kind
from library.scanner import natural_key as natural_key
from library.scanner import norm_path as norm_path
from library.scanner import normalize_key as normalize_key
from library.scanner import parse_episode_info as parse_episode_info
from library.scanner import root_is_anime as root_is_anime
from library.scanner import scan_library as scan_library
from library.scanner import scan_show as scan_show
from library.scanner import season_number as season_number
from library.scanner import show_id_for as show_id_for
from library.scanner import split_dir as split_dir


def _interval_kind_label(kind: str) -> str:
    return {
        "opening": tr("Опенинг"),
        "recap": tr("Рекап"),
        "ending": tr("Титры"),
        "preview": tr("Превью"),
    }.get(kind, kind or tr("Фрагмент"))


def read_intro_skip_cache(path: str) -> dict[str, Any]:
    raw = _read_json_file(path)
    items: list[dict[str, Any]] = []
    size = 0
    exists = False
    try:
        size = os.path.getsize(path)
        exists = True
    except OSError:
        pass

    episodes = raw.get("episodes") if isinstance(raw, dict) else None
    if isinstance(episodes, dict):
        for key, entry in episodes.items():
            if not isinstance(entry, dict):
                continue
            source = (
                "TheIntroDB"
                if str(key).startswith("theintrodb:")
                else ("AniSkip" if str(key).startswith("aniskip:") else "?")
            )
            label = str(key)
            match = re.match(r"theintrodb:(\d+):s(\d+):e(\d+)", str(key))
            if match:
                season = _ordinal(match.group(2))
                episode = _ordinal(match.group(3))
                if season is None or episode is None:
                    continue
                label = f"S{season:02d}E{episode:02d}"
            else:
                match = re.match(r"aniskip:(\d+):e(\d+)", str(key))
                if match:
                    episode = _ordinal(match.group(2))
                    if episode is None:
                        continue
                    label = f"E{episode:02d}"
            intervals = []
            raw_intervals = entry.get("intervals") or []
            if isinstance(raw_intervals, list):
                for interval in raw_intervals:
                    if not isinstance(interval, dict):
                        continue
                    start = parse_float(interval.get("start"), -1.0)
                    end = parse_float(interval.get("end"), -1.0)
                    if not 0 <= start < end:
                        continue
                    kind = str(interval.get("kind") or "")
                    intervals.append(
                        {
                            "kind": kind,
                            "label": _interval_kind_label(kind),
                            "start": start,
                            "end": end,
                        }
                    )
            items.append(
                {
                    "key": str(key),
                    "source": source,
                    "label": label,
                    "status": str(entry.get("status") or ("empty" if entry.get("empty") else "ok")),
                    "empty": bool(entry.get("empty")),
                    "intervals": intervals,
                    "intervals_count": len(intervals),
                    "updated": parse_float(entry.get("updated")),
                }
            )
    items.sort(key=lambda i: i["updated"], reverse=True)
    return {
        "path": path,
        "exists": exists,
        "size": size,
        "entries": items,
        "entries_count": len(items),
        "updated": parse_int(raw.get("updated")) if isinstance(raw, dict) else 0,
    }


def clear_intro_skip_cache(path: str) -> bool:
    try:
        os.remove(path)
        return True
    except FileNotFoundError:
        return False


def default_settings(config_dir: str, state_dir: str) -> dict[str, Any]:
    return load_settings(config_dir, state_dir)
