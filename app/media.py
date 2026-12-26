"""Media catalog, playback links and intro skip cache."""

from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, TypeVar

import library
from config import load_settings, parse_float, parse_int
from i18n import KIND_LABELS, tr
from library.progress import _read_json_file, apply_progress, end_threshold, path_index, resolve_all_progress
from library.progress import load_progress_entries as load_progress_entries
from library.progress import resume_position as episode_resume_position
from library.scanner import (
    _episode,
    _episode_order,
    _episodes_from_paths,
    _ordinal,
    _show,
    library_kind,
    norm_path,
    normalize_key,
    scan_library,
)
from library.scanner import episode_id_for as episode_id_for
from library.scanner import episode_label as episode_label
from library.scanner import file_basename as file_basename
from library.scanner import file_ext as file_ext
from library.scanner import is_extra_file as is_extra_file
from library.scanner import is_season_dir_name as is_season_dir_name
from library.scanner import is_url as is_url
from library.scanner import is_video_path as is_video_path
from library.scanner import natural_key as natural_key
from library.scanner import parse_episode_info as parse_episode_info
from library.scanner import root_is_anime as root_is_anime
from library.scanner import scan_show as scan_show
from library.scanner import season_number as season_number
from library.scanner import show_id_for as show_id_for
from library.scanner import split_dir as split_dir

if TYPE_CHECKING:
    from history.repository import HistoryRepository

T = TypeVar("T")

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
            dict(key=key, source=sources.get(key.partition(":")[0], "?") if ":" in key else "?", label=label,
                 status=str(entry.get("status")
                            or ("empty" if entry.get("empty") else "ok")), empty=bool(entry.get("empty")),
                 intervals=intervals, intervals_count=len(intervals), updated=parse_float(entry.get("updated"))))
    items.sort(key=lambda i: i["updated"], reverse=True)
    return dict(path=path, exists=exists, size=size, entries=items, entries_count=len(items),
                updated=parse_int(raw.get("updated")))

def clear_intro_skip_cache(path: str) -> bool:
    try:
        os.remove(path)
        return True
    except FileNotFoundError:
        return False

def default_settings(config_dir: str, state_dir: str) -> dict[str, Any]:
    return load_settings(config_dir, state_dir)

class MediaLibrary:
    """Cache filesystem scans and refresh progress on every request."""

    SCAN_TTL = 8.0

    def __init__(self, settings: dict[str, Any]):
        self.settings = settings
        self.repository: HistoryRepository | None = None
        self._lock = threading.RLock()
        self._snapshots: dict[str, Any] = {}
        self._catalog_revision = 0
        self._indexed_shows: list[library.ScannedShow] | None = None
        self._catalog: list[library.ScannedShow] = []
        self._entries: dict[str, library.LibraryShow] = {}
        self._index = library.PathIndex({}, {})
        self._per_show: dict[str, library.CachedShow] = {}
        self._raw: library.ScanResult | None = None
        self._raw_time = 0.0

    def invalidate(self) -> None:
        with self._lock:
            self._raw = None
            self._raw_time = 0.0
            self._indexed_shows = None
            self._catalog = []
            self._per_show.clear()
            self._index = library.PathIndex({}, {})
            self._snapshots.clear()

    def expire_scan(self):
        with self._lock:
            self._raw_time = 0

    def _raw_scan(self, force: bool = False) -> library.ScanResult:
        now = time.time()
        with self._lock:
            flags = self.settings.get("features", {})
            if (not force and self._raw is not None
                    and (not flags.get("autoScan", True) or now - self._raw_time < self.SCAN_TTL)):
                return self._raw
            roots = list(self.settings.get("library_roots") or [])
            if not flags.get("movie", True):
                roots = [
                    library_root for library_root in roots
                    if library_kind(library_root, self.settings.get("library_kinds", {})) != "movie"
                ]
            self._raw = scan_library(roots, previous=None if force else self._raw,
                                     kinds=self.settings.get("library_kinds"), sizes=flags.get("storage", True),
                                     dates=flags.get("recent", True), excluded=self.settings.get("library_roots") or ())
            if self.repository and self._indexed_shows is not self._raw["shows"]:
                from relink import identify

                identify(self.repository, self._raw["shows"])
                if flags.get("recent", True):
                    self.repository.discover(self._raw["shows"])
            self._raw_time = time.time()
            return self._raw

    def build(self, force_scan: bool = False) -> library.CatalogSnapshot:
        with self._lock:
            return self._build_snapshot(force_scan)

    def _catalog_with_retained_titles(self, raw):
        # Keep the disk scan and its file counts independent of retained cards.
        roots = {normalize_key(library_root["path"]): library_root["kind"] for library_root in raw["roots"]}
        if not roots or not self.repository:
            return raw["shows"]
        shows = {scanned_show["id"]: scanned_show for scanned_show in raw["shows"]}
        configured = {normalize_key(norm_path(library_root)) for library_root in self.settings["library_roots"]}
        missing = self.repository.sync_titles(raw["shows"])
        if not missing:
            return raw["shows"]
        # A moved series may still list a missing episode in a now-reused folder.
        live = {normalize_key(ep["path"]) for show in raw["shows"] for ep in show["episodes"]}
        for key, path, root, added, kind, saved in missing:
            current = shows.get(key)
            if roots.get(normalize_key(root)) != kind or (current and current["kind"] != kind):
                continue
            # A nested library takes ownership of its files. Mirror the scan's
            # exclusions so a missing card cannot claim a live file's progress.
            if kind == "movie":
                parent = normalize_key(os.path.dirname(path))
                if normalize_key(path) in live or (parent != normalize_key(root) and parent in configured):
                    continue
                episodes = [_episode(path, (None, None), movie=True)]
                episodes[0].update({"added": added, "missing": True})
            else:
                if normalize_key(path) in configured:
                    continue
                paths = {
                    episode_path: stamp
                    for episode_path, stamp in saved.items() if normalize_key(episode_path) not in live
                    and normalize_key(os.path.dirname(episode_path)) not in configured
                }
                if not paths:
                    continue
                episodes = _episodes_from_paths(dict.fromkeys(paths, (None, None)))
                for episode in episodes:
                    episode.update({"added": paths[episode["path"]], "missing": True})
                if current:
                    episodes.extend(current["episodes"])
                    episodes.sort(key=_episode_order)
            title = _show(path, root, kind, episodes)
            title["id"] = key
            title["folder"] = self.repository.original_titles.get(key, title["folder"])
            title["missing"] = current is None
            title["added"] = added
            shows[title["id"]] = title
        return list(shows.values())

    def _fileless_entries(self, entries, ratings):
        # Fileless titles never enter the filesystem index, resume matching or missing-file cleanup.
        current = {}
        for saved in entries:
            key = saved.id
            entry = library.LibraryShow(id=key, kind=saved.kind, folder=saved.title, added=saved.added, updated=0,
                                        fileless=True, tmdb_ref=saved.tmdb_ref, is_watched=saved.is_watched,
                                        watch_count=saved.watch_count, personal_rating=ratings.get(key, 0), seasons=[],
                                        episodes=[], episode_count=0, available_count=0, can_continue=False,
                                        has_progress=False, progress=None)
            previous = self._entries.get(key)
            current[key] = previous if previous == entry else entry

        self._entries = current
        return current.values()

    def _by_show(self, records: dict[str, T]) -> dict[str, dict[str, T]]:
        groups: dict[str, dict[str, T]] = {}
        for path, record in records.items():
            if match := self._index.by_path.get(path):
                groups.setdefault(match["show_id"], {})[path] = record
        return groups

    def _build_snapshot(self, force_scan: bool) -> library.CatalogSnapshot:
        # Treat snapshots as read-only. A new scan invalidates
        # references to old episodes and their indexes.
        raw = self._raw_scan(force=force_scan)
        if self._indexed_shows is not raw["shows"] or force_scan:
            self._catalog = self._catalog_with_retained_titles(raw)
            self._catalog_revision += 1
            self._indexed_shows = raw["shows"]
            self._index = path_index(self._catalog)
            self._per_show.clear()
        roots = list(self.settings.get("library_roots") or [])
        resolved_map, progress_summary = resolve_all_progress(
            self.settings, self._catalog, roots, index=self._index, snapshots=self._snapshots,
            moved=self.repository.moved_paths if self.repository else None)
        if self.repository:
            self.repository.merge(resolved_map, self._index.by_path)
        threshold = end_threshold(self.settings)
        spoilers = self.settings.get("features", {}).get("spoilers", False)
        if spoilers != getattr(self, "_spoilers", False):
            self._per_show.clear()
        self._spoilers = spoilers
        groups = self._by_show(resolved_map)
        shows = []
        entries, ratings = self.repository.library_extras() if self.repository else ([], {})
        counts_by_show = self._by_show(self.repository.play_counts()) if self.repository else {}
        matches = self.repository.options.get("matches", {}) if self.repository else {}
        for source in self._catalog:
            key = source["id"]
            group = groups.get(key, {})
            counts = counts_by_show.get(key, {})
            old = self._per_show.get(key)
            if old is None or old[:3] != (group, threshold, counts):
                show = apply_progress(source, group, threshold, spoilers, counts)
            else:
                show = old.show
            if show.get("personal_rating", 0) != ratings.get(key, 0) or show.get("tmdb_ref", "") != matches.get(
                    key, ""):
                show = show.copy()
                show["personal_rating"] = ratings.get(key, 0)
                show["tmdb_ref"] = matches.get(key, "")
            self._per_show[key] = library.CachedShow(group, threshold, counts, show)
            shows.append(show)
        shows.extend(self._fileless_entries(entries, ratings))
        shows.sort(
            key=lambda scanned_show: (-scanned_show["updated"], scanned_show["folder"].lower(), scanned_show["id"]))
        return library.CatalogSnapshot(shows=shows, roots=raw["roots"], episode_count=raw["episode_count"],
                                       show_count=len(shows), progress=progress_summary, scanned_at=int(self._raw_time
                                                                                                        or time.time()),
                                       catalog_revision=self._catalog_revision)

    def continue_items(self, force_scan: bool = False) -> list[library.LibraryShow]:
        built = self.build(force_scan=force_scan)
        return [show for show in built["shows"] if show.get("has_progress") and not show.get("missing")]

    def find_show(self, show_id: str, force_scan: bool = False) -> library.LibraryShow | None:
        return next((show for show in self.build(force_scan)["shows"] if show["id"] == show_id), None)

    def find_raw_show(self, show_id: str) -> library.ScannedShow | None:
        return next((show for show in self._raw_scan()["shows"] if show["id"] == show_id), None)

    def find_episode_by_path(self, path: str, force_scan: bool = False) -> library.EpisodeMatch | None:
        key = normalize_key(path)
        for show in self.build(force_scan=force_scan)["shows"]:
            if show.get("missing"):
                continue
            for episode in show["episodes"]:
                if not episode.get("missing") and normalize_key(episode["path"]) == key:
                    return {"show": show, "episode": episode}
        return None

    def resume_position_for(self, path: str) -> float:
        found = self.find_episode_by_path(path)
        if not found:
            return 0.0
        threshold = end_threshold(self.settings)
        return episode_resume_position(found["episode"], threshold)

    def contains_path(self, path: str) -> bool:
        return self.find_episode_by_path(path) is not None

class PlaybackLink(library.EpisodeMatch):
    next: library.Episode | None

@dataclass(frozen=True)
class CatalogIndex:
    revision: int | None = None
    shows: dict[str, library.LibraryShow] = field(default_factory=dict)
    playable: dict[str, PlaybackLink] = field(default_factory=dict)
    retained: dict[str, tuple[str, str]] = field(default_factory=dict)

    def update(self, catalog: library.CatalogSnapshot) -> "CatalogIndex":
        revision = catalog["catalog_revision"]
        shows = catalog["shows"]
        # Fileless entries can survive a scan unchanged. Only patch progress
        # within the same revision, when all playable paths are guaranteed stable.
        if self.revision == revision and self.shows.keys() == {show["id"] for show in shows}:
            changed = [show for show in shows if self.shows[show["id"]] is not show]
            if not changed:
                return self
            updates = {show["id"]: show for show in changed}
            return CatalogIndex(revision, self.shows | updates, self.playable | _playable(changed), self.retained)
        retained = {
            normalize_key(episode["path"]): (show["id"], episode["label"])
            for show in shows
            for episode in show["episodes"] if episode.get("missing")
        }
        return CatalogIndex(revision, {show["id"]: show for show in shows}, _playable(shows), retained)

def _playable(shows: list[library.LibraryShow]) -> dict[str, PlaybackLink]:
    index: dict[str, PlaybackLink] = {}
    for show in shows:
        if show.get("missing"):
            continue
        episodes = [item for item in show["episodes"] if not item.get("missing")]
        for position, episode in enumerate(episodes):
            following = episodes[position + 1] if position + 1 < len(episodes) else None
            index[normalize_key(episode["path"])] = PlaybackLink(show=show, episode=episode, next=following)
    return index
