"""Public media API and intro skip cache management."""

from __future__ import annotations

import os
import re
from typing import Any

from config import load_settings, parse_float, parse_int
from i18n import KIND_LABELS, tr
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


def _intro_label(key: str) -> str | None:
    if match := re.match(r"theintrodb:\d+:s(\d+):e(\d+)", key):
        season, episode = map(_ordinal, match.groups())
        return f"S{season:02d}E{episode:02d}" if season is not None and episode is not None else None
    if match := re.match(r"aniskip:\d+:e(\d+)", key):
        episode = _ordinal(match[1])
        return f"E{episode:02d}" if episode is not None else None
    return key


def _intervals(values):
    for interval in values if isinstance(values, list) else ():
        if not isinstance(interval, dict):
            continue
        start = parse_float(interval.get("start"), -1.0)
        end = parse_float(interval.get("end"), -1.0)
        if 0 <= start < end:
            kind = str(interval.get("kind") or "")
            label = tr(KIND_LABELS[kind]) if kind in KIND_LABELS else kind or tr("Фрагмент")
            yield dict(kind=kind, label=label, start=start, end=end)


def read_intro_skip_cache(path: str) -> dict[str, Any]:
    raw = _read_json_file(path)
    if not isinstance(raw, dict):
        raw = {}
    try:
        size = os.path.getsize(path)
        exists = True
    except OSError:
        size, exists = 0, False

    items = []
    episodes = raw.get("episodes")
    sources = {"theintrodb": "TheIntroDB", "aniskip": "AniSkip"}
    for key, entry in episodes.items() if isinstance(episodes, dict) else ():
        label = _intro_label(key)
        if label is None or not isinstance(entry, dict):
            continue
        intervals = list(_intervals(entry.get("intervals")))
        items.append(
            dict(
                key=key,
                source=sources.get(key.partition(":")[0], "?") if ":" in key else "?",
                label=label,
                status=str(entry.get("status") or ("empty" if entry.get("empty") else "ok")),
                empty=bool(entry.get("empty")),
                intervals=intervals,
                intervals_count=len(intervals),
                updated=parse_float(entry.get("updated")),
            )
        )
    items.sort(key=lambda i: i["updated"], reverse=True)
    return dict(
        path=path,
        exists=exists,
        size=size,
        entries=items,
        entries_count=len(items),
        updated=parse_int(raw.get("updated")),
    )


def clear_intro_skip_cache(path: str) -> bool:
    try:
        os.remove(path)
        return True
    except FileNotFoundError:
        return False


def default_settings(config_dir: str, state_dir: str) -> dict[str, Any]:
    return load_settings(config_dir, state_dir)
