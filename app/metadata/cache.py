"""Shared metadata cache and episode reads."""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, cast

from config import parse_float, parse_int
from metadata.models import CachedMetadata, EpisodeRating
from metadata.providers import (
    CACHE_TTL,
)
from metadata.titles import (
    _clean_title,
    normalize_title,
)


class MetadataCache:
    """Own the revision counters, shared locks and persistent metadata snapshot."""

    def __init__(self, settings: dict[str, Any], timeout: float = 8.0):
        self._invalidate: list[Callable[[bool], None]] = []
        self.settings = settings
        self.timeout = timeout
        self.language = "en" if settings.get("language") == "en" else "ru"
        self.control_dir = Path(settings["control_dir"])
        self.cache_dir = self.control_dir / "cache"
        self.image_dir = self.cache_dir / "images"
        self.downloads_enabled = settings.get("features", {}).get("online", True)
        self.meta_path = self.cache_dir / "metadata.json"
        self.mappings_file = settings.get("intro_mappings_file") or ""
        self.token_file = settings.get("intro_token_file") or ""
        self.lock = threading.RLock()
        self.disk_lock = threading.Lock()
        self.epoch = 0
        self.revisions_by_key: dict[str, int] = {}
        self.data: dict[str, Any] = self._load_meta()
        self.last_error: str | None = None
        self.generation = 0  # Increment after every successful metadata refresh.

    # Disk cache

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

    def publish_locked(self, key: str) -> dict[str, Any]:
        """Advance the title revision and capture both collections under the write lock."""
        self.generation += 1
        self.revisions_by_key[key] = self.generation
        return {
            "version": 1,
            "shows": self.data["shows"].copy(),
            "episode_ratings": self.data["episode_ratings"].copy(),
        }

    def save_meta(self, snapshot: dict[str, Any]) -> None:
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.meta_path.with_suffix(".json.tmp")
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(snapshot, handle, ensure_ascii=False, separators=(",", ":"))
            os.replace(tmp, self.meta_path)
        except OSError:
            pass

    def set_language(self, code: str) -> None:
        with self.lock:
            if self.language != code:
                self.language = code
                self._invalidate_requests()

    @property
    def locale(self) -> str:
        return "en-US" if self.language == "en" else "ru-RU"

    def cache_key(self, show: Mapping[str, Any]) -> str:
        if show.get("tmdb_ref"):
            return ("en:" if self.language == "en" else "") + "tmdb:" + show["tmdb_ref"]
        key = normalize_title(show.get("folder") or show.get("title") or "")
        if key and show.get("kind") == "movie":
            key = "movie:" + key
        # Unprefixed keys preserve the original Russian cache.
        return "en:" + key if key and self.language == "en" else key

    # Title mappings

    def mapping_for(self, show: Mapping[str, Any]) -> dict[str, Any] | None:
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

    # Freshness checks

    def _image_exists(self, filename: Any) -> bool:
        if not isinstance(filename, str) or not filename or "\x00" in filename:
            return False
        name = os.path.basename(filename)
        return (self.image_dir / name).is_file()

    def entry_needs_refresh(self, key: str, entry: Any, now: float) -> bool:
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

    def needs_refresh(self, show: Mapping[str, Any], now: float | None = None) -> bool:
        now = time.time() if now is None else now
        key = self.cache_key(show)
        with self.lock:
            entry = self.data["shows"].get(key)
        return self.entry_needs_refresh(key, entry, now)

    def revisions(self) -> tuple[int, dict[str, int]]:
        with self.lock:
            return self.epoch, self.revisions_by_key.copy()

    @property
    def cache_epoch(self) -> int:
        with self.lock:
            return self.epoch

    # Read-only access

    @staticmethod
    def other_language_key(key: str) -> str:
        return key[3:] if key.startswith("en:") else "en:" + key

    def other_language_entry(self, key: str) -> dict[str, Any]:
        entry = self.data["shows"].get(self.other_language_key(key))
        return entry if isinstance(entry, dict) else {}

    def cached(self, show: Mapping[str, Any]) -> CachedMetadata | None:
        key = self.cache_key(show)
        with self.lock:
            entry = self.data["shows"].get(key) or self.other_language_entry(key)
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
        data["genres"] = (
            [genre for genre in genres if isinstance(genre, str) and genre]
            if isinstance(genres, list)
            else []
        )
        rating = parse_float(data.get("rating"), -1.0)
        data["rating"] = rating if 0 <= rating <= 10 else None
        for field in ("poster_file", "backdrop_file"):
            if not isinstance(data.get(field), str) or "\x00" in data[field]:
                data[field] = None
        identifier = data.get("tmdb_id")
        if identifier is not None and (
            isinstance(identifier, bool) or not isinstance(identifier, (str, int))
        ):
            data["tmdb_id"] = None
        # The projection sees only validated fields. Keep other provider fields intact.
        return cast(CachedMetadata, data)

    def poster_file(self, show: Mapping[str, Any]) -> Path | None:
        entry = self.cached(show)
        if not entry:
            return None
        filename = os.path.basename(str(entry.get("poster_file") or ""))
        if not filename:
            return None
        path = self.image_dir / filename
        return path if path.is_file() else None

    def backdrop_file(self, show: Mapping[str, Any]) -> Path | None:
        entry = self.cached(show)
        if not entry:
            return None
        filename = os.path.basename(str(entry.get("backdrop_file") or ""))
        if not filename:
            return None
        path = self.image_dir / filename
        return path if path.is_file() else None

    def on_invalidate(self, callback: Callable[[bool], None]) -> None:
        """Register a queue owner. Notifications run while holding the cache lock."""
        self._invalidate.append(callback)

    def allow_downloads(self, enabled):
        with self.lock:
            self.downloads_enabled = enabled
            if not enabled:
                for cancel in self._invalidate:
                    cancel(False)

    # Cache cleanup and statistics

    def _invalidate_requests(self) -> None:
        self.epoch += 1
        self.generation += 1
        self.revisions_by_key.clear()
        for cancel in self._invalidate:
            cancel(True)

    def clear_cache(self) -> None:
        with self.disk_lock:
            # Publish the empty snapshot and its generation together.
            self.meta_path.unlink(missing_ok=True)
            with self.lock:
                self._invalidate_requests()
                self.data = {"version": 1, "shows": {}, "episode_ratings": {}}
            try:
                shutil.rmtree(self.image_dir)
            except FileNotFoundError:
                pass

    def cache_info(self) -> dict[str, Any]:
        with self.lock:
            count = len(self.data["shows"])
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


class EpisodeCache:
    def __init__(self, cache: MetadataCache):
        self.cache = cache

    def rating_entry_locked(self, key: str) -> dict[str, Any] | None:
        ratings = self.cache.data.get("episode_ratings")
        entry = ratings.get(key) if isinstance(ratings, dict) else None
        return entry if isinstance(entry, dict) else None

    def rating_season_locked(self, key: str, season: int) -> dict[str, Any] | None:
        entry = self.rating_entry_locked(key)
        seasons = entry.get("seasons") if isinstance(entry, dict) else None
        item = seasons.get(str(int(season))) if isinstance(seasons, dict) else None
        return item if isinstance(item, dict) else None

    def rating_needs_refresh_locked(self, key: str, season: int, now: float) -> bool:
        item = self.rating_season_locked(key, season)
        if item is None:
            return True
        source = str(item.get("source") or "")
        if source == "tmdb":
            # Refresh legacy TMDB fallback entries without titles once.
            # Retry OMDb only after the backoff interval.
            if not item.get("titles_checked"):
                return True
            return now >= parse_float(item.get("retry_at"), 0.0)
        if source != "omdb":
            return True
        if not item.get("stills_checked"):
            # Fetch stills once for older cache formats.
            return True
        if not item.get("titles_checked"):
            # Fetch episode titles once for older cache formats.
            return True
        updated = parse_float(item.get("updated"), 0.0)
        return not (0 <= now - updated <= CACHE_TTL)

    def tmdb_id_for(self, key: str, show: Mapping[str, Any] | None = None) -> int:
        if show and show.get("tmdb_ref"):
            category, number = show["tmdb_ref"].split(":")
            return int(number) if category == "tv" else 0
        with self.cache.lock:
            show_entry = self.cache.data["shows"].get(key)
            if isinstance(show_entry, dict):
                tmdb_id = parse_int(show_entry.get("tmdb_id"), 0)
                if tmdb_id > 0:
                    return tmdb_id
            entry = self.rating_entry_locked(key)
            tmdb_id = parse_int(entry.get("tmdb_id"), 0) if entry else 0
            if tmdb_id > 0:
                return tmdb_id
        if show is not None:
            mapping = self.cache.mapping_for(show) or {}
            tmdb_id = parse_int(mapping.get("tmdb_id"), 0)
            if tmdb_id > 0:
                return tmdb_id
        return 0

    def episode_rating(self, show: Mapping[str, Any], season: Any, episode: Any) -> EpisodeRating | None:
        """Return a cached rating and vote count when available."""
        if not isinstance(show, dict):
            return None
        key = self.cache.cache_key(show)
        if not key:
            return None
        if isinstance(season, bool) or isinstance(episode, bool):
            return None
        season_number = parse_int(season, -1)
        episode_number = parse_int(episode, 0)
        if season_number < 0 or episode_number <= 0:
            return None
        with self.cache.lock:
            item = self.rating_season_locked(key, season_number) or self.rating_season_locked(
                self.cache.other_language_key(key), season_number
            )
            episodes = item.get("episodes") if isinstance(item, dict) else None
            raw = episodes.get(str(episode_number)) if isinstance(episodes, dict) else None
            if not isinstance(raw, dict):
                return None
            rating = parse_float(raw.get("rating"), -1.0)
            votes = max(0, parse_int(raw.get("votes"), 0))
            source = str(raw.get("source") or "TMDB")
        if not (0 < rating <= 10):
            return None
        return {"rating": round(rating, 1), "votes": votes, "source": source}

    def episode_title(self, show: Mapping[str, Any], season: Any, episode: Any) -> str:
        """Return the cached episode title without network access."""
        if not isinstance(show, dict):
            return ""
        key = self.cache.cache_key(show)
        if not key:
            return ""
        if isinstance(season, bool) or isinstance(episode, bool):
            return ""
        season_number = parse_int(season, -1)
        episode_number = parse_int(episode, 0)
        if season_number < 0 or episode_number <= 0:
            return ""
        with self.cache.lock:
            item = self.rating_season_locked(key, season_number) or self.rating_season_locked(
                self.cache.other_language_key(key), season_number
            )
            episodes = item.get("episodes") if isinstance(item, dict) else None
            raw = episodes.get(str(episode_number)) if isinstance(episodes, dict) else None
            title = raw.get("title") if isinstance(raw, dict) else ""
        return _clean_title(title)

    def still_file(self, show: Mapping[str, Any], season: Any, episode: Any) -> Path | None:
        """Return the local episode still if already downloaded."""
        if not isinstance(show, dict):
            return None
        key = self.cache.cache_key(show)
        if not key:
            return None
        if isinstance(season, bool) or isinstance(episode, bool):
            return None
        season_number = parse_int(season, -1)
        episode_number = parse_int(episode, 0)
        if season_number < 0 or episode_number <= 0:
            return None
        with self.cache.lock:
            item = self.rating_season_locked(key, season_number) or self.rating_season_locked(
                self.cache.other_language_key(key), season_number
            )
            episodes = item.get("episodes") if isinstance(item, dict) else None
            raw = episodes.get(str(episode_number)) if isinstance(episodes, dict) else None
            filename = os.path.basename(str(raw.get("still") or "")) if isinstance(raw, dict) else ""
        if not filename or "\x00" in filename:
            return None
        path = self.cache.image_dir / filename
        return path if path.is_file() else None

    def show_title_for_ratings(self, key: str, show: Mapping[str, Any] | None = None) -> str:
        with self.cache.lock:
            entry = self.cache.data["shows"].get(key)
            if isinstance(entry, dict):
                title = str(entry.get("original_title") or entry.get("title") or "").strip()
                if title:
                    return title
        if show is not None:
            return str(show.get("title") or show.get("folder") or "").strip()
        return ""
