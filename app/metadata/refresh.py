"""Fetch show metadata and coordinate refreshes under the cache revision lock."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from config import parse_float, parse_int
from metadata.artwork import Artwork
from metadata.cache import MetadataCache
from metadata.models import ShowMetadata
from metadata.providers import RETRY_AFTER_FAILURE
from metadata.search import TitleLookup


class ShowRefresh:
    def __init__(
        self,
        cache: MetadataCache,
        token: Callable[[], str],
        fetch: Callable[..., ShowMetadata | None],
        activate: Callable[[str, object], None],
    ):
        self.cache = cache
        self._token = token
        self.fetch = fetch
        self.activate = activate
        self._worker: threading.Thread | None = None
        self._queued: dict[str, Mapping[str, Any]] = {}
        self._fetching: set[tuple[int, str]] = set()
        self._failed: dict[str, float] = {}
        cache.on_invalidate(self.cancel)

    def cancel(self, reset: bool) -> None:
        self._queued.clear()
        if reset:
            self._failed.clear()

    def busy(self) -> bool:
        with self.cache.lock:
            return bool(self._fetching or self._worker and self._worker.is_alive())

    def prefetch(self, shows: Sequence[Mapping[str, Any]], *, expected_epoch: int | None = None) -> bool:
        # Read the token once per pass even if many folders are queued.
        if not self.cache.downloads_enabled or not shows or not self._token():
            return False
        now = time.time()
        with self.cache.lock:
            epoch = self.cache.epoch
            if expected_epoch is not None and expected_epoch != epoch:
                return False
            pending = {
                key: show
                for show in shows
                if (key := self.cache.cache_key(show))
                and (epoch, key) not in self._fetching
                and not self._recently_failed(key, now)
            }
            entries = self.cache.data["shows"].copy()
        needed = {
            key: show
            for key, show in pending.items()
            if self.cache.entry_needs_refresh(key, entries.get(key), now)
        }
        with self.cache.lock:
            if epoch != self.cache.epoch:
                return False
            if not self.cache.downloads_enabled:
                return False
            self._queued.update(needed)
            if self._worker is not None:
                return True
            if not self._queued:
                return False
            self._worker = threading.Thread(target=self._prefetch_worker, daemon=True, name="tmdb-prefetch")
            self._worker.start()
            return True

    def _prefetch_worker(self) -> None:
        while True:
            with self.cache.lock:
                if not self._queued:
                    self._worker = None
                    return
                key = next(iter(self._queued))
                show = self._queued.pop(key)
                epoch = self.cache.epoch
            try:
                self.ensure_show(show, epoch=epoch)
            except Exception as exc:
                self.cache.last_error = type(exc).__name__

    def ensure_show(
        self, show: Mapping[str, Any], force: bool = False, *, epoch: int | None = None
    ) -> dict[str, Any] | None:
        key = self.cache.cache_key(show)
        if not key:
            return None
        now = time.time()
        with self.cache.lock:
            if epoch is not None and epoch != self.cache.epoch:
                return None
            epoch = self.cache.epoch
            existing = self.cache.data["shows"].get(key)
            existing_copy = dict(existing) if isinstance(existing, dict) else None
            if (
                not force
                and isinstance(existing, dict)
                and not self.cache.entry_needs_refresh(key, existing, now)
            ):
                return existing_copy
            if (epoch, key) in self._fetching:
                return existing_copy
            self._fetching.add((epoch, key))

        try:
            result = self.fetch(show, epoch)
        except Exception as exc:  # noqa: BLE001
            self.cache.last_error = type(exc).__name__
            result = None

        with self.cache.disk_lock:
            with self.cache.lock:
                self._fetching.discard((epoch, key))
                if self.cache.epoch != epoch:
                    return None
                if result is None:
                    self._failed[key] = time.time()
                    return existing_copy
                self.cache.data["shows"][key] = result
                if result.get("image_retry"):
                    self._failed[key] = time.time()
                else:
                    self._failed.pop(key, None)
                self.cache.last_error = None
                snapshot = self.cache.publish_locked(key)
            self.cache.save_meta(snapshot)
        self.activate(key, result.get("tmdb_id"))
        return dict(result)

    def _recently_failed(self, key: str, now: float) -> bool:
        return now - self._failed.get(key, 0.0) < RETRY_AFTER_FAILURE


class ShowSource:
    def __init__(self, cache: MetadataCache, lookup: TitleLookup, artwork: Artwork, token: Callable[[], str]):
        self.cache = cache
        self.lookup = lookup
        self.artwork = artwork
        self.token = token

    def _identify(self, show, token) -> tuple[int, str, str]:
        if show.get("tmdb_ref"):
            category, number = show["tmdb_ref"].split(":")
            tmdb_id = int(number)
            source = "selection"
        else:
            category = "movie" if show.get("kind") == "movie" else "tv"
            mapping = {} if category == "movie" else self.cache.mapping_for(show) or {}
            tmdb_id = parse_int(mapping.get("tmdb_id"), 0)
            source = "mapping" if tmdb_id > 0 else "search"
        if tmdb_id <= 0:
            with self.cache.lock:
                existing = self.cache.other_language_entry(self.cache.cache_key(show))
                tmdb_id = parse_int(existing.get("tmdb_id"), 0)

        if tmdb_id <= 0:
            tmdb_id = self.lookup.search_show(show.get("folder") or "", token, category) or 0
        return tmdb_id, category, source

    def fetch(self, show: Mapping[str, Any], epoch: int) -> ShowMetadata | None:
        token = self.token()
        if not token:
            self.cache.last_error = "no_token"
            return None
        tmdb_id, category, source = self._identify(show, token)
        if tmdb_id <= 0:
            self.cache.last_error = "no_match"
            return None
        details = self.lookup.fetch_details(tmdb_id, token, category)
        if details is None:
            self.cache.last_error = "details_failed"
            return None
        movie = category == "movie"
        images = self.artwork.for_show(tmdb_id, movie, details, epoch)
        if movie:
            details = dict(
                details,
                name=details.get("title"),
                original_name=details.get("original_title"),
                first_air_date=details.get("release_date"),
            )
        first_air = str(details.get("first_air_date") or "")
        year = parse_int(first_air[:4], 0) if len(first_air) >= 4 else 0
        genres = []
        for genre in details.get("genres") or []:
            if isinstance(genre, dict) and genre.get("name"):
                genres.append(str(genre["name"]))

        result: ShowMetadata = {
            "tmdb_id": tmdb_id,
            "title": str(details.get("name") or details.get("original_name") or show.get("folder") or ""),
            "original_title": str(details.get("original_name") or ""),
            "overview": str(details.get("overview") or ""),
            "year": year or None,
            "genres": genres[:4],
            "rating": round(parse_float(details.get("vote_average"), 0.0), 1) or None,
            "seasons": parse_int(details.get("number_of_seasons"), 0) or None,
            "episodes": parse_int(details.get("number_of_episodes"), 0) or None,
            "status": str(details.get("status") or ""),
            "image_retry": images.retry,
            "poster_file": images.poster,
            "backdrop_file": images.backdrop,
            "updated": int(time.time()),
            "source": source,
        }
        return result
