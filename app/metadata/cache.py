from __future__ import annotations

import json
import os
import shutil
import threading
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from config import parse_float
from metadata.providers import (
    CACHE_TTL,
    RETRY_AFTER_FAILURE,
    read_token_file,
)
from metadata.titles import (
    normalize_title,
)


class MetadataCache:
    """Own the revision counters, shared locks and persistent metadata snapshot."""

    def __init__(self, settings: dict[str, Any], timeout: float = 8.0):
        self.settings = settings
        self.timeout = timeout
        self.language = "en" if settings.get("language") == "en" else "ru"
        self.control_dir = Path(settings["control_dir"])
        self.cache_dir = self.control_dir / "cache"
        self.image_dir = self.cache_dir / "images"
        self._downloads = settings.get("features", {}).get("online", True)
        self.meta_path = self.cache_dir / "metadata.json"
        self.mappings_file = settings.get("intro_mappings_file") or ""
        self.token_file = settings.get("intro_token_file") or ""
        self._lock = threading.RLock()
        self._disk_lock = threading.Lock()
        self._epoch = 0
        self._queued: dict[str, dict[str, Any]] = {}
        self._revisions: dict[str, int] = {}
        self._meta: dict[str, Any] = self._load_meta()
        self._worker: threading.Thread | None = None
        self._fetching: set[tuple[int, str]] = set()
        self._failed: dict[str, float] = {}
        self._rating_queue: OrderedDict[tuple[str, int], dict[str, Any]] = OrderedDict()
        self._rating_worker: threading.Thread | None = None
        self._rating_fetching: set[tuple[str, int]] = set()
        self._rating_failed: dict[tuple[str, int], float] = {}
        self._rating_pending: dict[str, dict[str, Any]] = {}
        self.last_error: str | None = None
        self.generation = 0  # растёт после каждого успешного обновления метаданных

    # ---------- кэш на диске ----------

    def _load_meta(self) -> dict[str, Any]:
        try:
            with open(self.meta_path, "r", encoding="utf-8-sig") as handle:
                raw = json.load(handle)
            if isinstance(raw, dict) and isinstance(raw.get("shows"), dict):
                ratings = raw.get("episode_ratings")
                return {
                    "version": 1,
                    "shows": raw["shows"],
                    "episode_ratings": ratings if isinstance(ratings, dict) else {},
                }
        except (OSError, ValueError, RecursionError):
            pass
        return {"version": 1, "shows": {}, "episode_ratings": {}}

    def _save_meta(self, snapshot: dict[str, Any]) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.meta_path.with_suffix(".json.tmp")
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(snapshot, handle, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, self.meta_path)
        except OSError:
            pass

    def _token(self) -> str:
        return read_token_file(self.token_file)

    def set_language(self, code: str) -> None:
        with self._lock:
            if self.language != code:
                self.language = code
                self._invalidate_requests()

    @property
    def locale(self) -> str:
        return "en-US" if self.language == "en" else "ru-RU"

    def cache_key(self, show: dict[str, Any]) -> str:
        if show.get("tmdb_ref"):
            return ("en:" if self.language == "en" else "") + "tmdb:" + show["tmdb_ref"]
        key = normalize_title(show.get("folder") or show.get("title") or "")
        if key and show.get("kind") == "movie":
            key = "movie:" + key
        # Unprefixed keys preserve the original Russian cache.
        return "en:" + key if key and self.language == "en" else key

    # ---------- привязки ----------

    def _mapping_for(self, show: dict[str, Any]) -> dict[str, Any] | None:
        if not self.mappings_file:
            return None
        try:
            with open(self.mappings_file, "r", encoding="utf-8-sig") as handle:
                raw = json.load(handle)
        except (OSError, ValueError, RecursionError):
            return None
        shows = raw.get("shows") if isinstance(raw, dict) else None
        if not isinstance(shows, dict):
            return None
        wanted = {
            normalize_title(show.get("folder")),
            normalize_title(show.get("title")),
            normalize_title(os.path.basename(str(show.get("show_dir") or "").rstrip("/\\"))),
        }
        wanted.discard("")
        for key, value in shows.items():
            if str(key).startswith("_") or not isinstance(value, dict):
                continue
            if normalize_title(key) in wanted:
                return value
        return None

    # ---------- проверка свежести ----------

    def _image_exists(self, filename: Any) -> bool:
        if not isinstance(filename, str) or not filename or "\x00" in filename:
            return False
        name = os.path.basename(filename)
        return (self.image_dir / name).is_file()

    def _entry_needs_refresh(self, key: str, entry: Any, now: float) -> bool:
        if not isinstance(entry, dict):
            return True
        updated = parse_float(entry.get("updated"), 0.0)
        if not 0 <= now - updated <= CACHE_TTL or entry.get("image_retry"):
            return True
        if entry.get("poster_file") and not self._image_exists(entry.get("poster_file")):
            return True
        if entry.get("backdrop_file") and not self._image_exists(entry.get("backdrop_file")):
            return True
        return False

    def _recently_failed(self, key: str, now: float) -> bool:
        return now - self._failed.get(key, 0.0) < RETRY_AFTER_FAILURE

    def needs_refresh(self, show: dict[str, Any], now: float | None = None) -> bool:
        now = time.time() if now is None else now
        key = self.cache_key(show)
        with self._lock:
            entry = self._meta["shows"].get(key)
        return self._entry_needs_refresh(key, entry, now)

    def revisions(self) -> tuple[int, dict[str, int]]:
        with self._lock:
            return self._epoch, self._revisions.copy()

    @property
    def cache_epoch(self) -> int:
        with self._lock:
            return self._epoch

    def is_fetching(self) -> bool:
        with self._lock:
            worker = self._worker
            rating_worker = self._rating_worker
            return bool(
                (worker is not None and worker.is_alive())
                or (rating_worker is not None and rating_worker.is_alive())
                or self._fetching
                or self._rating_fetching
                or self._rating_queue
            )

    # ---------- публичное чтение ----------

    @staticmethod
    def _other_language_key(key: str) -> str:
        return key[3:] if key.startswith("en:") else "en:" + key

    def _other_language_entry(self, key: str) -> dict[str, Any]:
        entry = self._meta["shows"].get(self._other_language_key(key))
        return entry if isinstance(entry, dict) else {}

    def cached(self, show: dict[str, Any]) -> dict[str, Any] | None:
        key = self.cache_key(show)
        with self._lock:
            entry = self._meta["shows"].get(key) or self._other_language_entry(key)
            if not isinstance(entry, dict) or not entry:
                return None
            data = dict(entry)
        year = str(data.get("year") or "")
        if not year.isascii() or not year.isdecimal() or len(year) > 4:
            data["year"] = None
        for field in ("title", "original_title", "overview"):
            if not isinstance(data.get(field), str):
                data[field] = ""
        genres = data.get("genres")
        data["genres"] = [s for s in genres if isinstance(s, str) and s] if isinstance(genres, list) else []
        rating = parse_float(data.get("rating"), -1.0)
        data["rating"] = rating if 0 <= rating <= 10 else None
        for field in ("poster_file", "backdrop_file"):
            if not isinstance(data.get(field), str) or "\x00" in data[field]:
                data[field] = None
        return data

    def poster_file(self, show: dict[str, Any]) -> Path | None:
        entry = self.cached(show)
        if not entry:
            return None
        filename = os.path.basename(str(entry.get("poster_file") or ""))
        if not filename:
            return None
        path = self.image_dir / filename
        return path if path.is_file() else None

    def backdrop_file(self, show: dict[str, Any]) -> Path | None:
        entry = self.cached(show)
        if not entry:
            return None
        filename = os.path.basename(str(entry.get("backdrop_file") or ""))
        if not filename:
            return None
        path = self.image_dir / filename
        return path if path.is_file() else None

    def allow_downloads(self, enabled):
        with self._lock:
            self._downloads = enabled
            if not enabled:
                self._queued.clear()
                self._rating_queue.clear()
                self._rating_pending.clear()

    # ---------- очистка и статистика ----------

    def _invalidate_requests(self) -> None:
        self._epoch += 1
        self.generation += 1
        self._queued.clear()
        self._revisions.clear()
        self._failed.clear()
        self._rating_queue.clear()
        self._rating_fetching.clear()
        self._rating_failed.clear()
        self._rating_pending.clear()

    def clear_cache(self) -> None:
        with self._disk_lock:
            # Публикуем пустой снимок и его поколение одновременно.
            self.meta_path.unlink(missing_ok=True)
            with self._lock:
                self._invalidate_requests()
                self._meta = {"version": 1, "shows": {}, "episode_ratings": {}}
            try:
                shutil.rmtree(self.image_dir)
            except FileNotFoundError:
                pass

    def cache_info(self) -> dict[str, Any]:
        with self._lock:
            count = len(self._meta["shows"])
        files = 0
        size = 0
        try:
            with os.scandir(self.image_dir) as paths:
                for path in paths:
                    try:
                        if path.is_file():
                            size += path.stat().st_size
                            files += 1
                    except OSError:
                        continue
        except OSError:
            pass
        return {"metadata_entries": count, "image_files": files, "image_bytes": size}
