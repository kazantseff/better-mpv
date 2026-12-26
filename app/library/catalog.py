"""Combine scans, retained titles and progress and index each published revision."""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .models import (
    CachedShow,
    CatalogSnapshot,
    Episode,
    EpisodeMatch,
    LibraryShow,
    PathIndex,
    PlaybackProgress,
    ScannedShow,
    ScanResult,
)
from .progress import apply_progress, end_threshold
from .progress import resume_position as episode_resume_position
from .resume import path_index, resolve_all_progress
from .scanner import (
    _episode_order,
    _episodes_from_paths,
    _movie,
    _series,
    library_kind,
    norm_path,
    normalize_key,
    scan_library,
)

if TYPE_CHECKING:
    from history.repository import HistoryRepository


class MediaLibrary:
    """Cache filesystem scans and refresh progress on every request."""

    SCAN_TTL = 8.0

    def __init__(self, settings: dict[str, Any]):
        self.settings = settings
        self.repository: HistoryRepository | None = None
        self._lock = threading.RLock()
        self._snapshots: dict[str, Any] = {}
        self._catalog_revision = 0
        self._indexed_shows: list[ScannedShow] | None = None
        self._catalog: list[ScannedShow] = []
        self._entries: dict[str, LibraryShow] = {}
        self._index = PathIndex({}, {})
        self._per_show: dict[str, CachedShow] = {}
        self._raw: ScanResult | None = None
        self._raw_time = 0.0
        self._last_built: CatalogSnapshot | None = None

    def invalidate(self) -> None:
        with self._lock:
            self._raw = None
            self._raw_time = 0.0
            self._last_built = None
            self._indexed_shows = None
            self._catalog = []
            self._per_show.clear()
            self._index = PathIndex({}, {})
            self._snapshots.clear()

    def expire_scan(self):
        with self._lock:
            self._raw_time = 0

    def _raw_scan(self, force: bool = False) -> ScanResult:
        now = time.time()
        with self._lock:
            flags = self.settings.get("features", {})
            if (
                not force
                and self._raw is not None
                and (not flags.get("autoScan", True) or now - self._raw_time < self.SCAN_TTL)
            ):
                return self._raw
            roots = list(self.settings.get("library_roots") or [])
            if not flags.get("movie", True):
                roots = [
                    library_root
                    for library_root in roots
                    if library_kind(library_root, self.settings.get("library_kinds", {})) != "movie"
                ]
            self._raw = scan_library(
                roots,
                previous=None if force else self._raw,
                kinds=self.settings.get("library_kinds"),
                sizes=flags.get("storage", True),
                dates=flags.get("recent", True),
                excluded=self.settings.get("library_roots") or (),
            )
            if self.repository and self._indexed_shows is not self._raw["shows"]:
                from relink import identify

                identify(self.repository, self._raw["shows"])
                if flags.get("recent", True):
                    self.repository.discover(self._raw["shows"])
            self._raw_time = time.time()
            return self._raw

    def build(self, force_scan: bool = False) -> CatalogSnapshot:
        with self._lock:
            return self._build_snapshot(force_scan)

    def _catalog_with_retained_titles(self, raw):
        # Keep the disk scan and its file counts independent of retained cards.
        roots = {normalize_key(library_root["path"]): library_root["kind"] for library_root in raw["roots"]}
        if not roots or not self.repository:
            return raw["shows"]
        shows = {scanned_show["id"]: scanned_show for scanned_show in raw["shows"]}
        configured = {
            normalize_key(norm_path(library_root)) for library_root in self.settings["library_roots"]
        }
        for key, path, root, added, kind, saved in self.repository.sync_titles(raw["shows"]):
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
                paths = {
                    episode_path: stamp
                    for episode_path, stamp in saved.items()
                    if normalize_key(os.path.dirname(episode_path)) not in configured
                }
                if not paths:
                    continue
                episodes = _episodes_from_paths(paths, dict.fromkeys(paths, (None, None)))
                for episode in episodes:
                    episode.update(added=paths[episode["path"]], missing=True)
                if current:
                    episodes.extend(current["episodes"])
                    episodes.sort(key=_episode_order)
                title = _series(path, root, kind, episodes)
            title.update(
                id=key,
                folder=self.repository.original_titles.get(key, title["folder"]),
                missing=current is None,
                added=added,
            )
            shows[title["id"]] = title
        return list(shows.values())

    def _fileless_entries(self, entries, ratings):
        # Fileless titles never enter the filesystem index, resume matching or missing-file cleanup.
        current = {}
        for saved in entries:
            key = saved.id
            entry = LibraryShow(
                id=key,
                kind=saved.kind,
                folder=saved.title,
                added=saved.added,
                updated=0,
                fileless=True,
                tmdb_ref=saved.tmdb_ref,
                is_watched=saved.is_watched,
                watch_count=saved.watch_count,
                personal_rating=ratings.get(key, 0),
                seasons=[],
                episodes=[],
                episode_count=0,
                available_count=0,
                can_continue=False,
                has_progress=False,
                progress=None,
            )
            previous = self._entries.get(key)
            current[key] = previous if previous == entry else entry

        self._entries = current
        return current.values()

    def _build_snapshot(self, force_scan: bool) -> CatalogSnapshot:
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
            self.settings,
            self._catalog,
            roots,
            index=self._index,
            snapshots=self._snapshots,
            moved=self.repository.moved_paths if self.repository else None,
        )
        if self.repository:
            self.repository.merge(resolved_map, self._index.by_path)
        threshold = end_threshold(self.settings)
        spoilers = self.settings.get("features", {}).get("spoilers", False)
        if spoilers != getattr(self, "_spoilers", False):
            self._per_show.clear()
        self._spoilers = spoilers
        groups: dict[str, dict[str, PlaybackProgress]] = {}
        for path, entry in resolved_map.items():
            show_id = self._index.by_path[path]["show_id"]
            groups.setdefault(show_id, {})[path] = entry
        shows = []
        entries, ratings = self.repository.library_extras() if self.repository else ([], {})
        counts_by_show: dict[str, dict[str, int]] = {}
        if self.repository:
            for path, count in self.repository.play_counts().items():
                episode_match = self._index.by_path.get(path)
                if episode_match:
                    counts_by_show.setdefault(episode_match["show_id"], {})[path] = count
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
            if show.get("personal_rating", 0) != ratings.get(key, 0) or show.get(
                "tmdb_ref", ""
            ) != matches.get(key, ""):
                show = show.copy()
                show["personal_rating"] = ratings.get(key, 0)
                show["tmdb_ref"] = matches.get(key, "")
            self._per_show[key] = CachedShow(group, threshold, counts, show)
            shows.append(show)
        shows.extend(self._fileless_entries(entries, ratings))
        shows.sort(
            key=lambda scanned_show: (
                -scanned_show["updated"],
                scanned_show["folder"].lower(),
                scanned_show["id"],
            )
        )
        result: CatalogSnapshot = {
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

    def continue_items(self, force_scan: bool = False) -> list[LibraryShow]:
        built = self.build(force_scan=force_scan)
        return [show for show in built["shows"] if show.get("has_progress") and not show.get("missing")]

    def find_show(self, show_id: str, force_scan: bool = False) -> LibraryShow | None:
        for show in self.build(force_scan=force_scan)["shows"]:
            if show["id"] == show_id:
                return show
        return None

    def find_raw_show(self, show_id: str) -> ScannedShow | None:
        for show in self._raw_scan()["shows"]:
            if show["id"] == show_id:
                return show
        return None

    def find_episode_by_path(self, path: str, force_scan: bool = False) -> EpisodeMatch | None:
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


class PlaybackLink(EpisodeMatch):
    next: Episode | None


@dataclass(frozen=True)
class CatalogIndex:
    revision: int | None = None
    shows: dict[str, LibraryShow] = field(default_factory=dict)
    playable: dict[str, PlaybackLink] = field(default_factory=dict)
    retained: dict[str, tuple[str, str]] = field(default_factory=dict)

    def update(self, catalog: CatalogSnapshot) -> "CatalogIndex":
        revision = catalog["catalog_revision"]
        shows = catalog["shows"]
        # Fileless entries can survive a scan unchanged. Only patch progress
        # within the same revision, when all playable paths are guaranteed stable.
        if self.revision == revision and self.shows.keys() == {show["id"] for show in shows}:
            changed = [show for show in shows if self.shows[show["id"]] is not show]
            if not changed:
                return self
            return CatalogIndex(
                revision,
                self.shows | {show["id"]: show for show in changed},
                self.playable | _playable(changed),
                self.retained,
            )
        retained = {
            normalize_key(episode["path"]): (show["id"], episode["label"])
            for show in shows
            for episode in show["episodes"]
            if episode.get("missing")
        }
        return CatalogIndex(revision, {show["id"]: show for show in shows}, _playable(shows), retained)


def _playable(shows: list[LibraryShow]) -> dict[str, PlaybackLink]:
    index: dict[str, PlaybackLink] = {}
    for show in shows:
        if show.get("missing"):
            continue
        episodes = [item for item in show["episodes"] if not item.get("missing")]
        for position, episode in enumerate(episodes):
            following = episodes[position + 1] if position + 1 < len(episodes) else None
            index[normalize_key(episode["path"])] = PlaybackLink(show=show, episode=episode, next=following)
    return index
