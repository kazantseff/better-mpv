"""Библиотека сериалов/аниме и прогресс просмотра (только чтение).

Правила разбора серий, сортировки и выбора следующей серии повторяют
mpv/scripts/resume_last.lua, чтобы центр управления и плеер понимали друг
друга одинаково. Файлы прогресса здесь никогда не изменяются.
"""
from __future__ import annotations

from i18n import tr
import threading
import hashlib
import json
import os
import re
import time
from typing import Any

from config import load_settings, parse_float, parse_int


def end_threshold(settings: dict[str, Any]) -> float:
    return max(0.0, parse_float(settings.get("end_threshold_seconds"), 5.0))

VIDEO_EXTS = {
    "mkv", "mp4", "avi", "mov", "m4v", "wmv", "webm", "ts", "m2ts", "flv",
    "mpg", "mpeg", "ogm", "ogv",
}

_EXTRA_WORD_RE = re.compile(
    r"(?<![^\W_])(?:ncop|nced|creditless|textless|clean[\s._-]+(?:opening|ending|op|ed)"
    r"|trailer|teaser|preview|pv|cm|menu)\d*(?![^\W_])"
)
_SEASON_S_RE = re.compile(r"^(?:season[\s_-]*\d+|s\d{1,2})$", re.IGNORECASE)
_CYRILLIC_SEASON_RE = re.compile(r"сезон", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Пути и имена
# ---------------------------------------------------------------------------

def file_basename(path: Any) -> str:
    text = str(path or "")
    return text[max(text.rfind("/"), text.rfind("\\")) + 1:]


def split_dir(path: Any) -> str:
    text = str(path or "")
    if not text:
        return ""
    # Как string.match("^(.*)[/\\][^/\\]+$") в Lua.
    index = max(text.rfind("/"), text.rfind("\\"))
    if index < 0:
        return ""
    return text[:index]


def normalize_key(path: Any) -> str:
    return str(path or "").replace("\\", "/").lower()


def norm_path(path: Any) -> str:
    return os.path.normpath(str(path))


def file_ext(name: Any) -> str:
    base = file_basename(name)
    if "." not in base:
        return ""
    return base.rsplit(".", 1)[-1].lower()


def is_video_path(path: Any) -> bool:
    return file_ext(path) in VIDEO_EXTS


def is_url(path: Any) -> bool:
    return isinstance(path, str) and re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", path) is not None


def is_extra_file(name: Any) -> bool:
    return _EXTRA_WORD_RE.search(str(name or "").lower()) is not None


def is_season_dir_name(name: Any) -> bool:
    text = str(name or "").strip()
    if not text:
        return False
    if _SEASON_S_RE.match(text):
        return True
    if _CYRILLIC_SEASON_RE.search(text) and re.search(r"\d", text) and len(text) <= 20:
        return True
    return False


def _ordinal(digits: str) -> int | None:
    # Число должно помещаться в свойство int QML. Длинные коды из имён
    # файлов не должны прерывать загрузку всего сезона.
    value = parse_int(digits, -1)
    return value if 0 <= value <= 2**31 - 1 else None


def season_number(name: Any) -> int | None:
    match = re.search(r"\d+", str(name or ""))
    return _ordinal(match.group(0)) if match else None


def _pad_digits(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        digits = match.group(0)
        return digits.zfill(12) if len(digits) < 12 else digits

    return re.sub(r"\d+", repl, text)


def natural_key(path: Any) -> tuple[str, str]:
    name = file_basename(path).lower()
    return (_pad_digits(name), name)


def parse_episode_info(path: Any) -> dict[str, Any]:
    path_str = str(path or "")
    parent = split_dir(path_str)
    parent_name = file_basename(parent)
    info: dict[str, Any] = {
        "dir": parent,
        "show_dir": parent,
        "season_dir": parent,
        "season": None,
        "episode": None,
    }
    if parent and is_season_dir_name(parent_name):
        info["season_dir"] = parent
        up = split_dir(parent)
        info["show_dir"] = up if up else parent
        info["season"] = season_number(parent_name)

    name = file_basename(path_str).lower()
    match = re.search(r"s(\d{1,2})[\s_.\-]*e(\d+)", name)
    if not match:
        match = re.search(r"(?<!\d)(\d{1,2})x(\d+)(?!\d)", name)
    if match:
        season_from_name = parse_int(match.group(1), 0)
        episode = _ordinal(match.group(2))
        if season_from_name > 0:
            info["season"] = season_from_name
        if episode:
            info["episode"] = episode

    if not info["episode"]:
        patterns = (
            r"(?:^|[\s._\-])ep?(\d+)",
            r"\s-\s(\d+)\s*(?=[.(\[]|$)",
            r"[\s_\-](\d{2,3})\s*[\(\[]",
            r"\[(\d{1,3})\]",
        )
        for pattern in patterns:
            found = re.search(pattern, name)
            if found:
                value = _ordinal(found.group(1))
                if value:
                    info["episode"] = value
                    break

    info["title"] = file_basename(info["show_dir"])
    return info


def episode_label(info: dict[str, Any], path: Any) -> str:
    episode = info.get("episode")
    season = info.get("season")
    if episode:
        if season:
            return f"S{int(season):02d}E{int(episode):02d}"
        return f"E{int(episode):02d}"
    if season:
        return f"S{int(season):02d}"
    return os.path.splitext(file_basename(path))[0]


def _hash_id(value: str, length: int = 12) -> str:
    return hashlib.sha1(value.encode("utf-8", "replace")).hexdigest()[:length]


def show_id_for(show_dir: Any) -> str:
    return _hash_id(normalize_key(norm_path(show_dir)))


def episode_id_for(path: Any) -> str:
    return _hash_id(normalize_key(norm_path(path)))


def root_is_anime(root: Any) -> bool:
    lower = normalize_key(norm_path(root))
    return re.search(r"(?:^|/)(anime|аниме)(?:/|$)", lower) is not None


# ---------------------------------------------------------------------------
# Сканирование
# ---------------------------------------------------------------------------

def _file_info(entry, sizes, dates):
    if not sizes and not dates:
        return None, 0
    try:
        stat = entry.stat()
        stamp = getattr(stat, "st_birthtime", stat.st_mtime) if dates else 0
        return stat.st_size if sizes else None, stamp
    except OSError:
        return None, 0


def _movies(root, root_keys, sizes, dates):
    # A movie is one playable file. Never follow subdirectory links recursively.
    folders = [root]
    for folder in folders:
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        if entry.name.startswith("."):
                            continue
                        if folder == root and entry.is_dir(follow_symlinks=False):
                            if normalize_key(entry.path) not in root_keys:
                                folders.append(entry.path)
                        elif entry.is_file() and is_video_path(entry.name) and not is_extra_file(entry.name):
                            yield norm_path(entry.path), _file_info(entry, sizes, dates)
                    except OSError:
                        continue
        except OSError:
            continue


def _movie(path, root, info, previous):
    size, created = info
    if previous and previous["kind"] == "movie" and previous["root"] == root:
        item = previous["episodes"][0]
        if (item.get("bytes"), item.get("created")) == info:
            return previous
    filename = file_basename(path)
    title = os.path.splitext(filename)[0]
    episode = dict(id=episode_id_for(path), path=path, filename=filename, season=0,
                   episode=0, label=tr("Фильм"), bytes=size, created=created)
    return dict(id=show_id_for(path), folder=title, show_dir=path, root=root, kind="movie",
                episodes=[episode], episode_count=1, seasons=[dict(season=0, label=tr("Фильм"),
                episode_count=1, watched_count=0, started_count=0)])


def scan_show(show_dir: str, previous: list[dict[str, Any]] | None = None, *,
              sizes=True, dates=True, root_keys=()) -> list[dict[str, Any]]:
    show_dir = norm_path(show_dir)
    direct: list[str] = []
    info_by_path = {}
    season_dirs: list[tuple[tuple[int, tuple[str, str]], str]] = []

    try:
        with os.scandir(show_dir) as entries:
            for entry in entries:
                try:
                    is_dir = entry.is_dir()
                    is_file = entry.is_file()
                except OSError:
                    continue
                if is_dir:
                    if is_season_dir_name(entry.name) and normalize_key(entry.path) not in root_keys:
                        number = season_number(entry.name)
                        sort_key = (number if number is not None else 10**6, natural_key(entry.name))
                        season_dirs.append((sort_key, entry.path))
                elif is_file and is_video_path(entry.name) and not is_extra_file(entry.name):
                    direct.append(norm_path(entry.path))
                    info_by_path[direct[-1]] = _file_info(entry, sizes, dates)
    except OSError:
        return []

    season_dirs.sort(key=lambda item: item[0])

    paths: list[str] = []
    for _, season_path in season_dirs:
        try:
            with os.scandir(season_path) as entries:
                for entry in entries:
                    try:
                        if entry.is_file() and is_video_path(entry.name) and not is_extra_file(entry.name):
                            paths.append(norm_path(entry.path))
                            info_by_path[paths[-1]] = _file_info(entry, sizes, dates)
                    except OSError:
                        continue
        except OSError:
            continue
    paths.extend(direct)
    # Обход каталогов остаётся полным. Имена, регистр и расположение
    # сравниваем буквально, чтобы не пропустить переименование файла.
    if previous and len(previous) == len(paths) and all(
            info_by_path.get(ep["path"]) == (ep.get("bytes"), ep.get("created")) for ep in previous):
        return previous

    return _episodes_from_paths(paths, info_by_path)


def _episode_order(ep):
    return ep["season"], ep["episode"] or 10**6, natural_key(ep["path"])


def _episodes_from_paths(paths, info_by_path):
    episodes: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    for path in paths:
        key = normalize_key(path)
        if key in seen_paths:
            continue
        seen_paths.add(key)
        info = parse_episode_info(path)
        season = info.get("season")
        episode = info.get("episode")
        episodes.append({
            "id": episode_id_for(path),
            "bytes": info_by_path[path][0], "created": info_by_path[path][1],
            "path": path,
            "filename": file_basename(path),
            "season": int(season) if season else 0,
            "episode": int(episode) if episode else 0,
            "label": episode_label(info, path),
        })

    episodes.sort(key=_episode_order)
    return episodes


def _season_label(season: int) -> str:
    return tr('Сезон {}').format(season) if season > 0 else tr("Эпизоды")


def library_kind(root: str, kinds: dict[str, str]) -> str:
    return kinds.get(root) or ("anime" if root_is_anime(root) else "series")


def _series(show_dir, root, kind, episodes):
    seasons_map: dict[int, dict[str, Any]] = {}
    for ep in episodes:
        season = ep["season"]
        if season not in seasons_map:
            seasons_map[season] = {
                "season": season,
                "label": _season_label(season),
                "episode_count": 0,
                "watched_count": 0,
                "started_count": 0,
            }
        seasons_map[season]["episode_count"] += 1

    folder = file_basename(show_dir)
    return {
        "id": show_id_for(show_dir),
        "folder": folder,
        "show_dir": show_dir,
        "root": root,
        "kind": kind,
        "episode_count": len(episodes),
        "seasons": [seasons_map[k] for k in sorted(seasons_map)],
        "episodes": episodes,
    }


def scan_library(roots: list[str], previous: dict[str, Any] | None = None,
                 kinds: dict[str, str] | None = None, *, sizes=True, dates=True, excluded=()) -> dict[str, Any]:
    root_keys = {normalize_key(norm_path(r)) for r in (*roots, *excluded)}
    old = {show["show_dir"]: show for show in (previous or {}).get("shows", [])}
    shows: list[dict[str, Any]] = []
    roots_info: list[dict[str, Any]] = []
    seen_show_dirs: set[str] = set()

    for root in roots:
        root = norm_path(root)
        kind = library_kind(root, kinds or {})
        info: dict[str, Any] = {
            "path": root,
            "exists": os.path.isdir(root),
            "kind": kind,
            "show_count": 0,
            "episode_count": 0,
        }
        roots_info.append(info)
        if not info["exists"]:
            continue
        if kind == "movie":
            for path, stats in sorted(_movies(root, root_keys, sizes, dates), key=lambda row: natural_key(row[0])):
                key = normalize_key(path)
                if key in seen_show_dirs:
                    continue
                seen_show_dirs.add(key)
                shows.append(_movie(path, root, stats, old.get(path)))
                info["show_count"] += 1
                info["episode_count"] += 1
            continue

        try:
            with os.scandir(root) as entries:
                dirs = []
                for entry in entries:
                    try:
                        if entry.is_dir() and not entry.name.startswith("."):
                            dirs.append((natural_key(entry.name), entry.path))
                    except OSError:
                        continue
        except OSError:
            continue

        dirs.sort(key=lambda item: item[0])
        for _, show_dir in dirs:
            show_dir = norm_path(show_dir)
            key = normalize_key(show_dir)
            if key in seen_show_dirs or key in root_keys:
                continue
            prior = old.get(show_dir)
            episodes = scan_show(show_dir, prior["episodes"] if prior else None,
                                 sizes=sizes, dates=dates, root_keys=root_keys)
            if not episodes:
                continue
            seen_show_dirs.add(key)
            if prior and prior["episodes"] is episodes and prior["root"] == root and prior["kind"] == kind:
                shows.append(prior)
                info["show_count"] += 1
                info["episode_count"] += len(episodes)
                continue

            show = _series(show_dir, root, kind, episodes)
            shows.append(show)
            info["show_count"] += 1
            info["episode_count"] += len(episodes)

    if previous and len(previous["shows"]) == len(shows) and all(
        a is b for a, b in zip(shows, previous["shows"])
    ):
        shows = previous["shows"]
    return {
        "shows": shows,
        "roots": roots_info,
        "episode_count": sum(show["episode_count"] for show in shows),
    }


# ---------------------------------------------------------------------------
# Прогресс
# ---------------------------------------------------------------------------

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
        # При чтении в середине записи оставляем последний целый снимок.
        return previous


def _make_entry(path: str, position: Any, duration: Any, updated: Any, finished: Any = None) -> dict[str, Any]:
    pos = parse_float(position)
    dur = parse_float(duration)
    return {
        "path": str(path),
        "position": pos,
        "duration": dur,
        "updated": parse_float(updated),
        "finished": finished if isinstance(finished, bool) else None,
    }


def load_progress_entries(settings: dict[str, Any], *, snapshots: dict[str, Any] | None = None) -> dict[str, Any]:
    """Читает watch_progress.json, при отсутствии — старый last_watched.json."""
    state_file = settings.get("resume_state_file")
    legacy_file = settings.get("resume_legacy_state_file")
    def read(path: str | None) -> Any:
        if not path:
            return None
        previous = snapshots.get(path) if snapshots is not None else None
        data = _read_json_file(path, previous=previous)
        if isinstance(data, dict) and data.get("entries") == []:
            # Lua может сериализовать пустую таблицу как массив.
            data = dict(data, entries={})
        if snapshots is None:
            return data
        if data is None:
            snapshots.pop(path, None)
        elif isinstance(data, dict) and (isinstance(data.get("entries"), dict) or isinstance(data.get("path"), str)):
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
                    entries.append(_make_entry(
                        item["path"], item.get("position"), item.get("duration"),
                        item.get("updated"), item.get("finished"),
                    ))
        elif isinstance(raw.get("path"), str) and raw["path"]:
            entries.append(_make_entry(
                raw["path"], raw.get("position"), raw.get("duration"), raw.get("updated"), raw.get("finished"),
            ))

        if legacy_file and raw.get("legacy_migrated") is not True:
            legacy = read(legacy_file)
            if isinstance(legacy, dict) and isinstance(legacy.get("path"), str) and legacy["path"]:
                known = {normalize_key(e["path"]) for e in entries}
                if normalize_key(legacy["path"]) not in known:
                    entries.append(_make_entry(
                        legacy["path"], legacy.get("position"), legacy.get("duration"), legacy.get("updated"), legacy.get("finished"),
                    ))
                    legacy_used = True
    elif legacy_file:
        legacy = read(legacy_file)
        if isinstance(legacy, dict) and isinstance(legacy.get("path"), str) and legacy["path"]:
            entries.append(_make_entry(
                legacy["path"], legacy.get("position"), legacy.get("duration"), legacy.get("updated"), legacy.get("finished"),
            ))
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

    exact = {hit["path"] for candidate in candidates
             if (hit := by_norm.get(normalize_key(candidate))) and not hit.get("missing")}
    if len(exact) == 1:
        return next(iter(exact))

    matches = by_basename.get(base.lower()) or []
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]["path"]

    # Несколько файлов с одинаковым именем: выбираем совпадение по папке сезона/шоу.
    matching_show = [item for item in matches
                     if parse_episode_info(item["path"])["title"].lower() == show_comp.lower()]
    if season_comp:
        same_season = [item for item in matching_show
                       if parse_episode_info(item["path"])["season"] == season_number(season_comp)]
        if len(same_season) == 1:
            return same_season[0]["path"]
        return None
    if len(matching_show) == 1:
        return matching_show[0]["path"]
    # При неоднозначном совпадении не назначаем чужой прогресс по порядку папок.
    return None


def _path_index(raw_shows: list[dict[str, Any]]) -> tuple[dict, dict]:
    by_norm: dict[str, dict[str, Any]] = {}
    by_basename: dict[str, list[dict[str, Any]]] = {}
    for show in raw_shows:
        for ep in show["episodes"]:
            item = {"path": ep["path"], "show_id": show["id"]}
            by_norm[normalize_key(ep["path"])] = item
            # Retained cards accept exact progress only, never a relocated file's progress.
            if ep.get("missing") or show.get("missing"):
                item["missing"] = True
                continue
            by_basename.setdefault(ep["filename"].lower(), []).append(item)

    return by_norm, by_basename


def _resolve_all_progress(
    settings: dict[str, Any],
    raw_shows: list[dict[str, Any]],
    roots: list[str],
    *,
    index: tuple[dict, dict] | None = None,
    snapshots: dict[str, Any] | None = None,
    moved=None,
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    progress = load_progress_entries(settings, snapshots=snapshots)
    threshold = end_threshold(settings)
    by_norm, by_basename = index or _path_index(raw_shows)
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
        if not finished and dur > 0 and pos >= dur - threshold:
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
        # При равном времени прямой путь надёжнее перенесённого.
        if existing is None or (item["updated"], not item["relocated"]) > (
            existing["updated"], not existing["relocated"]
        ):
            resolved_map[normalize_key(target["path"])] = item

    summary = {
        "source": progress["source"],
        "legacy_used": progress["legacy_used"],
        "unresolved": unresolved,
        "state_file": progress["state_file"],
        "relocated_count": sum(1 for e in resolved_map.values() if e["relocated"]),
    }
    return resolved_map, summary


def _apply_progress_to_shows(
    raw_shows: list[dict[str, Any]],
    resolved_map: dict[str, dict[str, Any]],
    threshold: float,
    spoilers: bool = False,
    play_counts: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    shows: list[dict[str, Any]] = []
    for raw in raw_shows:
        episodes: list[dict[str, Any]] = []
        seasons = {item["season"]: dict(item) for item in raw["seasons"]}
        watched_count = 0
        started_count = 0

        for ep in raw["episodes"]:
            ep_copy = dict(ep)
            if spoilers and raw["kind"] != "movie" and not ep["episode"] and not ep["season"]:
                # Unnumbered files normally use the filename as the label, even in Continue.
                ep_copy["label"] = f"#{len(episodes) + 1}"
            path = normalize_key(ep["path"])
            ep_copy["play_count"] = play_counts.get(path, 0) if play_counts else 0
            entry = resolved_map.get(path)
            if entry:
                pos = entry["position"]
                dur = entry["duration"]
                finished = bool(entry["finished"]) or (dur > 0 and pos >= dur - threshold)
                percent = max(0.0, min(1.0, pos / dur)) if dur > 0 else 0.0
                ep_copy["progress"] = {
                    "position": pos,
                    "duration": dur,
                    "finished": finished,
                    "updated": entry["updated"],
                    "percent": round(percent, 4),
                }
                if finished:
                    watched_count += 1
                    season_info = seasons.get(ep_copy["season"])
                    if season_info is not None:
                        season_info["watched_count"] += 1
                elif pos > 0:
                    started_count += 1
                    season_info = seasons.get(ep_copy["season"])
                    if season_info is not None:
                        season_info["started_count"] += 1
            else:
                ep_copy["progress"] = None
            episodes.append(ep_copy)

        # Keep all watch marks, but only offer playback for files still on disk.
        playable = [ep for ep in episodes if not ep.get("missing")]
        with_progress = [ep for ep in episodes if ep["progress"] is not None]
        with_progress.sort(key=lambda e: (e["progress"]["updated"], e["path"]), reverse=True)
        candidates = [ep for ep in with_progress if not ep.get("missing")] or with_progress
        active = next((ep for ep in candidates if not ep["progress"]["finished"]),
                      candidates[0] if candidates else None)

        progress_summary = None
        updated = 0.0
        if active is not None:
            active_index = episodes.index(active)
            later = episodes[active_index + 1:]
            next_ep = next((ep for ep in later if not ep.get("missing")), None)
            active_progress = active["progress"]
            if active_progress["finished"] or active.get("missing"):
                # Bulk marks can leave holes before or after the last finished item.
                next_ep = next((e for e in later + episodes[:active_index]
                                if not e.get("missing") and not (e["progress"] or {}).get("finished")), None)
            updated = max(ep["progress"]["updated"] for ep in with_progress)

            def target_for(episode: dict[str, Any] | None) -> float:
                if not episode or not episode["progress"]:
                    return 0.0
                ep_progress = episode["progress"]
                if ep_progress["finished"]:
                    return 0.0
                if ep_progress["duration"] > 0 and ep_progress["position"] >= ep_progress["duration"] - threshold:
                    return 0.0
                return max(0.0, ep_progress["position"])

            if active.get("missing") and playable and not active_progress["finished"]:
                resume_path = next_ep["path"]
                resume_position = 0.0
                resume_kind = "start"
            elif not active_progress["finished"]:
                resume_path = active["path"]
                resume_position = max(0.0, active_progress["position"])
                resume_kind = "continue" if resume_position > 0 else "start"
            elif next_ep is not None:
                resume_path = next_ep["path"]
                resume_position = target_for(next_ep)
                resume_kind = "next"
            else:
                resume_path = active["path"]
                resume_position = 0.0
                resume_kind = "restart"

            remaining = 0.0
            if not active_progress["finished"] and active_progress["duration"] > 0:
                remaining = max(0.0, active_progress["duration"] - active_progress["position"])

            progress_summary = {
                "active_path": active["path"],
                "active_missing": active.get("missing", False),
                "active_episode_id": active["id"],
                "active_label": active["label"],
                "active_season": active["season"],
                "position": active_progress["position"],
                "duration": active_progress["duration"],
                "percent": active_progress["percent"],
                "finished": active_progress["finished"],
                "updated": active_progress["updated"],
                "next_path": next_ep["path"] if next_ep else None,
                "next_label": next_ep["label"] if next_ep else None,
                "resume_path": resume_path,
                "resume_position": resume_position,
                "resume_kind": resume_kind,
                "remaining": remaining,
                "finished_count": watched_count,
            }

        show = {
            "id": raw["id"],
            "folder": raw["folder"],
            "added": raw.get("added", 0),
            "show_dir": raw["show_dir"],
            "root": raw["root"],
            "kind": raw["kind"],
            "missing": raw.get("missing", False),
            "episode_count": raw["episode_count"],
            "available_count": len(playable),
            "can_continue": bool(with_progress and any(not (e["progress"] or {}).get("finished") for e in playable)),
            "seasons": [seasons[k] for k in sorted(seasons)],
            "episodes": episodes,
            "watched_count": watched_count,
            "play_count": min((ep["play_count"] for ep in episodes), default=0),
            "started_count": started_count,
            "progress": progress_summary,
            "updated": updated,
            "has_progress": progress_summary is not None,
        }
        shows.append(show)

    shows.sort(key=lambda s: (-s["updated"], s["folder"].lower(), s["id"]))
    return shows


def _episode_resume_position(episode: dict[str, Any], threshold: float) -> float:
    progress = episode.get("progress")
    if not progress:
        return 0.0
    dur = float(progress.get("duration") or 0.0)
    pos = float(progress.get("position") or 0.0)
    if progress.get("finished") or (dur > 0 and pos >= dur - threshold):
        return 0.0
    return max(0.0, pos)


# ---------------------------------------------------------------------------
# MediaLibrary
# ---------------------------------------------------------------------------

class MediaLibrary:
    """Кэширует скан файловой системы, но прогресс перечитывает при каждом запросе."""

    SCAN_TTL = 8.0

    def __init__(self, settings: dict[str, Any]):
        self.settings = settings
        self._lock = threading.RLock()
        self._snapshots: dict[str, Any] = {}
        self._catalog_revision = 0
        self._indexed_shows = None
        self._catalog = []
        self._entries = {}
        self._index = ({}, {})
        self._per_show: dict[str, tuple[dict, float, dict, dict]] = {}
        self._raw: dict[str, Any] | None = None
        self._raw_time = 0.0
        self._last_built: dict[str, Any] | None = None

    def invalidate(self) -> None:
        with self._lock:
            self._raw = None
            self._raw_time = 0.0
            self._last_built = None
            self._indexed_shows = None
            self._catalog = []
            self._per_show.clear()
            self._index = ({}, {})
            self._snapshots.clear()

    def expire_scan(self):
        with self._lock:
            self._raw_time = 0

    def _raw_scan(self, force: bool = False) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            flags = self.settings.get("features", {})
            if not force and self._raw is not None and (
                    not flags.get("autoScan", True) or now - self._raw_time < self.SCAN_TTL):
                return self._raw
            roots = list(self.settings.get("library_roots") or [])
            if not flags.get("movie", True):
                roots = [r for r in roots if library_kind(r, self.settings.get("library_kinds", {})) != "movie"]
            self._raw = scan_library(roots, previous=None if force else self._raw,
                                     kinds=self.settings.get("library_kinds"), sizes=flags.get("storage", True),
                                     dates=flags.get("recent", True), excluded=self.settings.get("library_roots") or ())
            if getattr(self, "journal", None) and self._indexed_shows is not self._raw["shows"]:
                from relink import identify
                identify(self.journal, self._raw["shows"])
                if flags.get("recent", True):
                    self.journal.discover(self._raw["shows"])
            self._raw_time = time.time()
            return self._raw

    def build(self, force_scan: bool = False) -> dict[str, Any]:
        with self._lock:
            return self._build_snapshot(force_scan)

    def _catalog_with_retained_titles(self, raw):
        # Keep the disk scan and its file counts independent of retained cards.
        roots = {normalize_key(r["path"]): r["kind"] for r in raw["roots"]}
        if not roots or not getattr(self, "journal", None):
            return raw["shows"]
        shows = {s["id"]: s for s in raw["shows"]}
        configured = {normalize_key(norm_path(r)) for r in self.settings["library_roots"]}
        for key, path, root, added, kind, saved in self.journal.sync_titles(raw["shows"]):
            current = shows.get(key)
            if roots.get(normalize_key(root)) != kind or (current and current["kind"] != kind):
                continue
            # A nested library takes ownership of its files. Mirror the scan's
            # exclusions so a missing card cannot claim a live file's progress.
            if kind == "movie":
                parent = normalize_key(os.path.dirname(path))
                if parent != normalize_key(root) and parent in configured:
                    continue
                title = _movie(path, root, (None, None), None)
                title["episodes"][0].update(added=added, missing=True)
            else:
                if normalize_key(path) in configured:
                    continue
                paths = {p: stamp for p, stamp in saved.items()
                         if normalize_key(os.path.dirname(p)) not in configured}
                if not paths:
                    continue
                episodes = _episodes_from_paths(paths, dict.fromkeys(paths, (None, None)))
                for ep in episodes:
                    ep.update(added=paths[ep["path"]], missing=True)
                if current:
                    episodes.extend(current["episodes"])
                    episodes.sort(key=_episode_order)
                title = _series(path, root, kind, episodes)
            title.update(id=key, folder=self.journal.original_titles.get(key, title["folder"]),
                         missing=current is None, added=added)
            shows[title["id"]] = title
        return list(shows.values())

    def _build_snapshot(self, force_scan: bool) -> dict[str, Any]:
        # Снимки доступны только для чтения. После нового обхода каталогов
        # ссылки на старые серии и их индексы не используются.
        raw = self._raw_scan(force=force_scan)
        if self._indexed_shows is not raw["shows"] or force_scan:
            self._catalog = self._catalog_with_retained_titles(raw)
            self._catalog_revision += 1
            self._indexed_shows = raw["shows"]
            self._index = _path_index(self._catalog)
            self._per_show.clear()
        roots = list(self.settings.get("library_roots") or [])
        resolved_map, progress_summary = _resolve_all_progress(
            self.settings, self._catalog, roots, index=self._index, snapshots=self._snapshots,
            moved=getattr(getattr(self, "journal", None), "moved_paths", None),
        )
        if getattr(self, "journal", None):
            self.journal.merge(resolved_map, self._index[0])
        threshold = end_threshold(self.settings)
        spoilers = self.settings.get("features", {}).get("spoilers", False)
        if spoilers != getattr(self, "_spoilers", False):
            self._per_show.clear()
        self._spoilers = spoilers
        groups: dict[str, dict] = {}
        for path, entry in resolved_map.items():
            show_id = self._index[0][path]["show_id"]
            groups.setdefault(show_id, {})[path] = entry
        shows = []
        entries, ratings = self.journal.library_extras() if getattr(self, "journal", None) else ([], {})
        counts_by_show = {}
        if getattr(self, "journal", None):
            for path, count in self.journal.play_counts().items():
                hit = self._index[0].get(path)
                if hit:
                    counts_by_show.setdefault(hit["show_id"], {})[path] = count
        matches = self.journal.options.get("matches", {}) if getattr(self, "journal", None) else {}
        for source in self._catalog:
            key = source["id"]
            group = groups.get(key, {})
            counts = counts_by_show.get(key, {})
            old = self._per_show.get(key)
            if old is None or old[:3] != (group, threshold, counts):
                show = _apply_progress_to_shows([source], group, threshold, spoilers, counts)[0]
            else:
                show = old[3]
            if (show.get("personal_rating", 0) != ratings.get(key, 0)
                    or show.get("tmdb_ref", "") != matches.get(key, "")):
                show = dict(show, personal_rating=ratings.get(key, 0), tmdb_ref=matches.get(key, ""))
            self._per_show[key] = (group, threshold, counts, show)
            shows.append(show)
        # Fileless titles never enter the filesystem index, resume matching or missing-file cleanup.
        current = {}
        for key, kind, title, added, watched, tmdb_ref in entries:
            entry = dict(id=key, kind=kind, folder=title, added=added, updated=0,
                         fileless=True, tmdb_ref=tmdb_ref, watched=bool(watched), play_count=int(watched),
                         personal_rating=ratings.get(key, 0),
                         seasons=[], episodes=[], episode_count=0, available_count=0,
                         can_continue=False, has_progress=False, progress=None)
            previous = self._entries.get(key)
            current[key] = previous if previous == entry else entry
            shows.append(current[key])
        self._entries = current
        shows.sort(key=lambda s: (-s["updated"], s["folder"].lower(), s["id"]))
        result = {
            "shows": shows,
            "roots": raw["roots"],
            "episode_count": raw["episode_count"],
            "show_count": len(shows),
            "progress": progress_summary,
            "scanned_at": int(self._raw_time or time.time()),
            "catalog_revision": self._catalog_revision,
        }
        self._last_built = result
        return result

    def continue_items(self, force_scan: bool = False) -> list[dict[str, Any]]:
        built = self.build(force_scan=force_scan)
        return [show for show in built["shows"] if show.get("has_progress") and not show.get("missing")]

    def find_show(self, show_id: str, force_scan: bool = False) -> dict[str, Any] | None:
        for show in self.build(force_scan=force_scan)["shows"]:
            if show["id"] == show_id:
                return show
        return None

    def find_raw_show(self, show_id: str) -> dict[str, Any] | None:
        for show in self._raw_scan()["shows"]:
            if show["id"] == show_id:
                return show
        return None

    def find_episode_by_path(self, path: str, force_scan: bool = False) -> dict[str, Any] | None:
        key = normalize_key(path)
        for show in self.build(force_scan=force_scan)["shows"]:
            if show.get("missing"):
                continue
            for ep in show["episodes"]:
                if not ep.get("missing") and normalize_key(ep["path"]) == key:
                    return {"show": show, "episode": ep}
        return None

    def resume_position_for(self, path: str) -> float:
        found = self.find_episode_by_path(path)
        if not found:
            return 0.0
        threshold = end_threshold(self.settings)
        return _episode_resume_position(found["episode"], threshold)

    def contains_path(self, path: str) -> bool:
        return self.find_episode_by_path(path) is not None


# ---------------------------------------------------------------------------
# Intro Skip cache и статус
# ---------------------------------------------------------------------------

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
            source = "TheIntroDB" if str(key).startswith("theintrodb:") else (
                "AniSkip" if str(key).startswith("aniskip:") else "?"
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
                    intervals.append({
                        "kind": kind,
                        "label": _interval_kind_label(kind),
                        "start": start,
                        "end": end,
                    })
            items.append({
                "key": str(key),
                "source": source,
                "label": label,
                "status": str(entry.get("status") or ("empty" if entry.get("empty") else "ok")),
                "empty": bool(entry.get("empty")),
                "intervals": intervals,
                "intervals_count": len(intervals),
                "updated": parse_float(entry.get("updated")),
            })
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
