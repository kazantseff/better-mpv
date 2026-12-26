"""Coalesce show refreshes and publish results under the cache revision lock."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from metadata.cache import MetadataCache
from metadata.models import ShowMetadata
from metadata.providers import (
    RETRY_AFTER_FAILURE,
)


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
