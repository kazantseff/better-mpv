"""Read-only local video discovery, episode numbering and natural ordering."""

import hashlib
import os
import re
from collections import Counter
from contextlib import suppress
from typing import Any

from config import parse_int
from i18n import tr
from library import Episode, LibraryRoot, ScannedShow, ScanResult, Season

VIDEO_EXTS = frozenset("mkv mp4 avi mov m4v wmv webm ts m2ts flv mpg mpeg ogm ogv".split())

_EXTRA_WORD_RE = re.compile(r"(?<![^\W_])(?:ncop|nced|creditless|textless|clean[\s._-]+(?:opening|ending|op|ed)"
                            r"|trailer|teaser|preview|pv|cm|menu)\d*(?![^\W_])")
_SEASON_S_RE = re.compile(r"^(?:season[\s_-]*\d+|s\d{1,2})$", re.IGNORECASE)
_CYRILLIC_SEASON_RE = re.compile(r"сезон", re.IGNORECASE)
_DASH_EPISODE = r"\s-\s(\d+)\s*(?=[.(\[]|$)"

def file_basename(path: Any) -> str:
    text = str(path or "")
    return text[max(text.rfind("/"), text.rfind("\\")) + 1:]

def split_dir(path: Any) -> str:
    text = str(path or "")
    # Match the Lua script even when path separators are mixed.
    index = max(text.rfind("/"), text.rfind("\\"))
    return text[:index] if index >= 0 else ""

def normalize_key(path: Any) -> str:
    return str(path or "").replace("\\", "/").lower()

def norm_path(path: Any) -> str:
    return os.path.normpath(str(path))

def file_ext(name: Any) -> str:
    _, dot, ext = file_basename(name).rpartition(".")
    return ext.lower() if dot else ""

def is_video_path(path: Any) -> bool:
    return file_ext(path) in VIDEO_EXTS

def is_url(path: Any) -> bool:
    return isinstance(path, str) and re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", path) is not None

def is_extra_file(name: Any) -> bool:
    return _EXTRA_WORD_RE.search(str(name or "").lower()) is not None

def is_season_dir_name(name: Any) -> bool:
    text = str(name or "").strip()
    return bool(
        _SEASON_S_RE.match(text) or (len(text) <= 20 and _CYRILLIC_SEASON_RE.search(text) and re.search(r"\d", text)))

def _ordinal(digits: str) -> int | None:
    # QML requires a signed integer. Long numeric filename codes
    # must not prevent the rest of the season from loading.
    value = parse_int(digits, -1)
    return value if 0 <= value <= 2**31 - 1 else None

def season_number(name: Any) -> int | None:
    match = re.search(r"\d+", str(name or ""))
    return _ordinal(match.group(0)) if match else None

def natural_key(path: Any) -> tuple[str, str]:
    name = file_basename(path).lower()
    return re.sub(r"\d+", lambda m: m[0].zfill(12), name), name

def episode_folders(path: Any) -> tuple[str, str, str]:
    """Return the immediate directory, show directory and optional season folder name."""
    parent = split_dir(path)
    folder = file_basename(parent)
    return (parent, split_dir(parent), folder) if is_season_dir_name(folder) else (parent, parent, "")

def _numbered_release_season(folder: str, prefix: str) -> int | None:
    # In "Title 2 - 01", the 2 may belong to the title itself.
    match = re.fullmatch(r"(.+)\s+(\d{1,2})", prefix.strip())
    if not match:
        return None
    title = re.sub(r"(?:\s*\[[^\[\]]*\])+$", "", folder.strip())
    if match[1].rstrip().casefold() == title.casefold():
        return int(match[2]) or None
    return None

def parse_episode_info(path: Any) -> dict[str, Any]:
    parent, show_dir, season_folder = episode_folders(path)
    show = show_dir or parent
    season = season_number(season_folder) if season_folder else None
    episode = None
    name = file_basename(path).lower()
    match = re.search(r"s(\d{1,2})[\s_.\-]*e(\d+)", name)
    if not match:
        match = re.search(r"(?<!\d)(\d{1,2})x(\d+)(?!\d)", name)
    if match:
        season = parse_int(match[1], 0) or season
        episode = _ordinal(match[2]) or None

    if not episode:
        patterns = (r"(?:^|[\s._\-])ep?(\d+)", _DASH_EPISODE, r"[\s_\-](\d{2,3})\s*[\(\[]", r"\[(\d{1,3})\]")
        for pattern in patterns:
            found = re.search(pattern, name)
            if found:
                episode = _ordinal(found[1]) or None
                if episode:
                    if pattern == _DASH_EPISODE and not season_folder and not match:
                        season = _numbered_release_season(file_basename(show), name[:found.start()])
                    break
    return dict(dir=parent, show_dir=show, season_dir=parent, title=file_basename(show), season=season, episode=episode)

def episode_label(info: dict[str, Any], path: Any) -> str:
    episode = info.get("episode")
    season = info.get("season")
    prefix = f"S{int(season):02d}" if season else ""
    suffix = f"E{int(episode):02d}" if episode else ""
    return prefix + suffix or os.path.splitext(file_basename(path))[0]

def show_id_for(show_dir: Any) -> str:
    key = normalize_key(norm_path(show_dir))
    return hashlib.sha1(key.encode("utf-8", "replace")).hexdigest()[:12]

def episode_id_for(path: Any) -> str:
    return show_id_for(path)

def root_is_anime(root: Any) -> bool:
    lower = normalize_key(norm_path(root))
    return re.search(r"(?:^|/)(anime|аниме)(?:/|$)", lower) is not None

def _file_info(entry, sizes, dates):
    if not sizes and not dates:
        return None, 0
    try:
        stat = entry.stat()
        stamp = getattr(stat, "st_birthtime", stat.st_mtime) if dates else 0
        return stat.st_size if sizes else None, stamp
    except OSError:
        return None, 0

def _contents(folder, root_keys, *, hidden=False, follow=True, sizes=True, dates=True, directories_only=False):
    """Read one level. A failed directory listing must not publish a partial show."""
    folders, videos = [], {}
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if not hidden and entry.name.startswith("."):
                    continue
                with suppress(OSError):
                    if entry.is_dir(follow_symlinks=follow):
                        if normalize_key(entry.path) not in root_keys:
                            folders.append(norm_path(entry.path))
                    elif (not directories_only and entry.is_file() and is_video_path(entry.name)
                          and not is_extra_file(entry.name)):
                        videos[norm_path(entry.path)] = _file_info(entry, sizes, dates)
    except OSError:
        return [], {}
    return folders, videos

def _season_order(path):
    name = file_basename(path)
    number = season_number(name)
    return number if number is not None else 10**6, natural_key(name)

def scan_show(show_dir: str, previous: list[Episode] | None = None, *, sizes=True, dates=True,
              root_keys=()) -> list[Episode]:
    folders, direct = _contents(norm_path(show_dir), root_keys, hidden=True, sizes=sizes, dates=dates)
    files = {}
    for folder in sorted(folders, key=_season_order):
        if is_season_dir_name(file_basename(folder)):
            _, videos = _contents(folder, root_keys, hidden=True, sizes=sizes, dates=dates)
            files.update(videos)
    files.update(direct)
    # Literal paths catch case-only renames.
    if (previous and len(previous) == len(files)
            and all(files.get(ep["path"]) == (ep.get("bytes"), ep.get("created")) for ep in previous)):
        return previous
    return _episodes_from_paths(files)

def _episode_order(episode):
    return episode["season"], episode["episode"] or 10**6, natural_key(episode["path"])

def _episode(path, stats, *, movie=False) -> Episode:
    info = {} if movie else parse_episode_info(path)
    return Episode(id=episode_id_for(path), path=path, filename=file_basename(path), season=info.get("season") or 0,
                   episode=info.get("episode") or 0, label=tr("Фильм") if movie else episode_label(info, path),
                   bytes=stats[0], created=stats[1])

def _episodes_from_paths(files) -> list[Episode]:
    unique: dict[str, Episode] = {}
    for path, stats in files.items():
        key = normalize_key(path)
        if key not in unique:
            unique[key] = _episode(path, stats)
    return sorted(unique.values(), key=_episode_order)

def _season_label(season: int) -> str:
    return tr("Сезон {}").format(season) if season > 0 else tr("Эпизоды")

def library_kind(root: str, kinds: dict[str, str]) -> str:
    return kinds.get(root) or ("anime" if root_is_anime(root) else "series")

def _show(path: str, root: str, kind: str, episodes: list[Episode]) -> ScannedShow:
    folder = file_basename(path)
    counts = Counter(ep["season"] for ep in episodes)
    seasons = [
        Season(season=n, label=tr("Фильм") if kind == "movie" else _season_label(n), episode_count=count,
               completed_episode_count=0, started_count=0) for n, count in sorted(counts.items())
    ]
    return ScannedShow(id=show_id_for(path), folder=os.path.splitext(folder)[0] if kind == "movie" else folder,
                       show_dir=path, root=root, kind=kind, episode_count=len(episodes), seasons=seasons,
                       episodes=episodes)

def _root_entries(root, movie, root_keys, sizes, dates):
    folders, videos = _contents(root, root_keys, follow=not movie, sizes=sizes, dates=dates, directories_only=not movie)
    if not movie:
        return folders, videos
    # Movies may live one folder deep. Never follow directory links.
    for folder in folders:
        _, nested = _contents(folder, root_keys, follow=False, sizes=sizes, dates=dates)
        videos.update(nested)
    return videos.keys(), videos

def scan_library(roots: list[str], previous: ScanResult | None = None, kinds: dict[str, str] | None = None, *,
                 sizes=True, dates=True, excluded=()) -> ScanResult:
    root_keys = {normalize_key(norm_path(library_root)) for library_root in (*roots, *excluded)}
    old = {show["show_dir"]: show for show in (previous["shows"] if previous else [])}
    shows: list[ScannedShow] = []
    roots_info: list[LibraryRoot] = []
    seen_show_dirs: set[str] = set()

    for root in map(norm_path, roots):
        kind = library_kind(root, kinds or {})
        info = LibraryRoot(path=root, exists=os.path.isdir(root), kind=kind, show_count=0, episode_count=0)
        roots_info.append(info)
        if not info["exists"]:
            continue
        paths, videos = _root_entries(root, kind == "movie", root_keys, sizes, dates)
        for path in sorted(paths, key=natural_key):
            key = normalize_key(path)
            if key in seen_show_dirs:
                continue
            prior = old.get(path)
            if prior and (prior["root"] != root or prior["kind"] != kind):
                prior = None
            previous_eps = prior["episodes"] if prior else None
            if kind == "movie":
                stats = videos[path]
                if previous_eps and (previous_eps[0].get("bytes"), previous_eps[0].get("created")) == stats:
                    episodes = previous_eps
                else:
                    episodes = [_episode(path, stats, movie=True)]
            else:
                episodes = scan_show(path, previous_eps, sizes=sizes, dates=dates, root_keys=root_keys)
            if episodes:
                seen_show_dirs.add(key)
                shows.append(prior if prior and episodes is previous_eps else _show(path, root, kind, episodes))
                info["show_count"] += 1
                info["episode_count"] += len(episodes)

    if (previous and len(previous["shows"]) == len(shows)
            and all(new is old_show for new, old_show in zip(shows, previous["shows"]))):
        shows = previous["shows"]
    return ScanResult(shows=shows, roots=roots_info, episode_count=sum(r["episode_count"] for r in roots_info))
