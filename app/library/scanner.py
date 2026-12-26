"""Read-only local video discovery, episode numbering and natural ordering."""

from __future__ import annotations

import hashlib
import os
import re
from typing import Any

from config import parse_int
from i18n import tr

from .models import Episode, LibraryRoot, ScannedShow, ScanResult

VIDEO_EXTS = {
    "mkv",
    "mp4",
    "avi",
    "mov",
    "m4v",
    "wmv",
    "webm",
    "ts",
    "m2ts",
    "flv",
    "mpg",
    "mpeg",
    "ogm",
    "ogv",
}

_EXTRA_WORD_RE = re.compile(
    r"(?<![^\W_])(?:ncop|nced|creditless|textless|clean[\s._-]+(?:opening|ending|op|ed)"
    r"|trailer|teaser|preview|pv|cm|menu)\d*(?![^\W_])"
)
_SEASON_S_RE = re.compile(r"^(?:season[\s_-]*\d+|s\d{1,2})$", re.IGNORECASE)
_CYRILLIC_SEASON_RE = re.compile(r"сезон", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Paths and names
# ---------------------------------------------------------------------------


def file_basename(path: Any) -> str:
    text = str(path or "")
    return text[max(text.rfind("/"), text.rfind("\\")) + 1 :]


def split_dir(path: Any) -> str:
    text = str(path or "")
    if not text:
        return ""
    # Match the directory portion using the same rules as the Lua script.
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
    # QML requires a signed integer. Long numeric filename codes
    # must not prevent the rest of the season from loading.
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
# Scanning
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
    episode = dict(
        id=episode_id_for(path),
        path=path,
        filename=filename,
        season=0,
        episode=0,
        label=tr("Фильм"),
        bytes=size,
        created=created,
    )
    return dict(
        id=show_id_for(path),
        folder=title,
        show_dir=path,
        root=root,
        kind="movie",
        episodes=[episode],
        episode_count=1,
        seasons=[
            dict(season=0, label=tr("Фильм"), episode_count=1, completed_episode_count=0, started_count=0)
        ],
    )


def scan_show(
    show_dir: str, previous: list[Episode] | None = None, *, sizes=True, dates=True, root_keys=()
) -> list[Episode]:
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
    # Walk all directories and compare literal names and locations
    # to catch even case-only renames.
    if (
        previous
        and len(previous) == len(paths)
        and all(
            info_by_path.get(episode["path"]) == (episode.get("bytes"), episode.get("created"))
            for episode in previous
        )
    ):
        return previous

    return _episodes_from_paths(paths, info_by_path)


def _episode_order(episode):
    return episode["season"], episode["episode"] or 10**6, natural_key(episode["path"])


def _episodes_from_paths(paths, info_by_path):
    episodes: list[Episode] = []
    seen_paths: set[str] = set()
    for path in paths:
        key = normalize_key(path)
        if key in seen_paths:
            continue
        seen_paths.add(key)
        info = parse_episode_info(path)
        season = info.get("season")
        episode = info.get("episode")
        episodes.append(
            {
                "id": episode_id_for(path),
                "bytes": info_by_path[path][0],
                "created": info_by_path[path][1],
                "path": path,
                "filename": file_basename(path),
                "season": int(season) if season else 0,
                "episode": int(episode) if episode else 0,
                "label": episode_label(info, path),
            }
        )

    episodes.sort(key=_episode_order)
    return episodes


def _season_label(season: int) -> str:
    return tr("Сезон {}").format(season) if season > 0 else tr("Эпизоды")


def library_kind(root: str, kinds: dict[str, str]) -> str:
    return kinds.get(root) or ("anime" if root_is_anime(root) else "series")


def _series(show_dir, root, kind, episodes):
    seasons_map: dict[int, dict[str, Any]] = {}
    for episode in episodes:
        season = episode["season"]
        if season not in seasons_map:
            seasons_map[season] = {
                "season": season,
                "label": _season_label(season),
                "episode_count": 0,
                "completed_episode_count": 0,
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
        "seasons": [seasons_map[season_number_key] for season_number_key in sorted(seasons_map)],
        "episodes": episodes,
    }


def scan_library(
    roots: list[str],
    previous: ScanResult | None = None,
    kinds: dict[str, str] | None = None,
    *,
    sizes=True,
    dates=True,
    excluded=(),
) -> ScanResult:
    root_keys = {normalize_key(norm_path(library_root)) for library_root in (*roots, *excluded)}
    old = {show["show_dir"]: show for show in (previous["shows"] if previous else [])}
    shows: list[ScannedShow] = []
    roots_info: list[LibraryRoot] = []
    seen_show_dirs: set[str] = set()

    for root in roots:
        root = norm_path(root)
        kind = library_kind(root, kinds or {})
        info: LibraryRoot = {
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
            for path, stats in sorted(
                _movies(root, root_keys, sizes, dates), key=lambda row: natural_key(row[0])
            ):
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
            episodes = scan_show(
                show_dir, prior["episodes"] if prior else None, sizes=sizes, dates=dates, root_keys=root_keys
            )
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

    if (
        previous
        and len(previous["shows"]) == len(shows)
        and all(
            scanned_show is previous_show for scanned_show, previous_show in zip(shows, previous["shows"])
        )
    ):
        shows = previous["shows"]
    return {
        "shows": shows,
        "roots": roots_info,
        "episode_count": sum(show["episode_count"] for show in shows),
    }
