"""Shared metadata cache and episode reads."""

import json
import os
import shutil
import threading
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any, cast

from config import parse_float, parse_int
from metadata import CachedMetadata, EpisodeRating, _clean_title, episode_release, normalize_title, ongoing_series
from metadata.providers import CACHE_TTL

ARTWORK_VERSION = 2  # Original-size posters and backdrops have their own cache filenames.

def needs_artwork_upgrade(entry: Mapping[str, Any]) -> bool:
    return (entry.get("artwork_version") != ARTWORK_VERSION and bool(entry.get("tmdb_id"))
            and bool(entry.get("poster_file") or entry.get("backdrop_file")))

def needs_series_upgrade(entry: Mapping[str, Any]) -> bool:
    if entry.get("status") in ("Ended", "Canceled"):
        return False
    if "ongoing" not in entry:
        return bool(entry.get("episodes") or entry.get("seasons") or ongoing_series(entry.get("status")))
    return entry["ongoing"] is True and "next_episode_to_air" not in entry

class MetadataCache:
    """Own the revision counters, shared locks and persistent metadata snapshot."""
    def __init__(self, settings: dict[str, Any], timeout: float = 8.0):
        self._invalidate: list[Callable[[], None]] = []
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
        self._save_at: float | None = None
        self.epoch = 0
        self.revisions_by_key: dict[str, int] = {}
        self.data: dict[str, Any] = self._load_meta()
        self.last_error: str | None = None
        self.generation = 0  # Increment after every successful metadata refresh.

    # Disk cache

    @staticmethod
    def _read_document(path: Path | str) -> dict[str, Any]:
        try:
            with open(path, encoding="utf-8-sig") as handle:
                raw = json.load(handle)
            if isinstance(raw, dict) and isinstance(raw.get("shows"), dict):
                return raw
        except (OSError, ValueError, RecursionError):
            pass
        return {"shows": {}}

    def _load_meta(self) -> dict[str, Any]:
        raw = self._read_document(self.meta_path)
        ratings = raw.get("episode_ratings")
        return {"version": 1, "shows": raw["shows"], "episode_ratings": ratings if isinstance(ratings, dict) else {}}

    def publish_locked(self, key: str) -> None:
        """Publish immediately in memory. Workers checkpoint long queues and flush on drain."""
        self.generation += 1
        self.revisions_by_key[key] = self.generation
        if self._save_at is None:
            self._save_at = time.monotonic() + 5

    def flush(self, *, pending: bool = False) -> None:
        # All mutations of either collection hold disk_lock. Readers can continue during JSON encoding.
        with self.disk_lock:
            if self._save_at is None or (pending and time.monotonic() < self._save_at):
                return
            with suppress(OSError):
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                tmp = self.meta_path.with_suffix(".json.tmp")
                with open(tmp, "w", encoding="utf-8") as handle:
                    json.dump(self.data, handle, ensure_ascii=False, separators=(",", ":"))
                os.replace(tmp, self.meta_path)
                self._save_at = None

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
        shows = self._read_document(self.mappings_file)["shows"]
        if not shows:
            return None
        wanted = {
            normalize_title(show.get("folder")),
            normalize_title(show.get("title")),
            normalize_title(os.path.basename(str(show.get("show_dir") or "").rstrip("/\\")))
        }
        wanted.discard("")
        for key, value in shows.items():
            if str(key).startswith("_") or not isinstance(value, dict):
                continue
            if normalize_title(key) in wanted:
                return value
        return None

    # Freshness checks

    def entry_needs_refresh(self, entry: Any, now: float) -> bool:
        if not isinstance(entry, dict):
            return True
        updated = parse_float(entry.get("updated"), 0.0)
        if needs_series_upgrade(entry) or needs_artwork_upgrade(entry):
            return True
        ttl = 24 * 3600 if entry.get("ongoing") is True else CACHE_TTL
        if not 0 <= now - updated <= ttl or entry.get("image_retry"):
            return True
        for field in ("poster_file", "backdrop_file"):
            name = entry.get(field)
            if name and (not isinstance(name, str) or "\x00" in name or self.image_file(name) is None):
                return True
        return False

    def needs_refresh(self, show: Mapping[str, Any], now: float | None = None) -> bool:
        now = time.time() if now is None else now
        key = self.cache_key(show)
        with self.lock:
            entry = self.data["shows"].get(key)
        return self.entry_needs_refresh(entry, now)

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
        episodes = data.get("episodes")
        data["episodes"] = episodes if type(episodes) is int and episodes > 0 else None
        active = data.get("status") not in ("Ended", "Canceled")
        data["next_episode_to_air"] = episode_release(data.get("next_episode_to_air")) if active else None
        # A completed run uses the series total, even if its finale is newer than the local files.
        data["last_episode_to_air"] = episode_release(data.get("last_episode_to_air")) if active else None
        data["ongoing"] = active and (data.get("ongoing") is True or ongoing_series(data.get("status"))
                                      or data["next_episode_to_air"] is not None)
        year = str(data.get("year") or "")
        if not year.isascii() or not year.isdecimal() or len(year) > 4:
            data["year"] = None
        for field in ("title", "original_title", "overview"):
            if not isinstance(data.get(field), str):
                data[field] = ""
        genres = data.get("genres")
        data["genres"] = ([genre for genre in genres
                           if isinstance(genre, str) and genre] if isinstance(genres, list) else [])
        rating = parse_float(data.get("rating"), -1.0)
        data["rating"] = rating if 0 <= rating <= 10 else None
        for field in ("poster_file", "backdrop_file"):
            if not isinstance(data.get(field), str) or "\x00" in data[field]:
                data[field] = None
        identifier = data.get("tmdb_id")
        if identifier is not None and (isinstance(identifier, bool) or not isinstance(identifier, (str, int))):
            data["tmdb_id"] = None
        # The projection sees only validated fields. Keep other provider fields intact.
        return cast(CachedMetadata, data)

    def image_file(self, value: Any) -> Path | None:
        filename = os.path.basename(str(value or ""))
        if not filename or "\x00" in filename:
            return None
        path = self.image_dir / filename
        return path if path.is_file() else None

    def _title_art(self, name: str | None) -> Path | None:
        # Distinct lookup keys can share one TMDB release, even while offline.
        if not name:
            return None
        resized = os.path.basename(name).removeprefix("original_")
        return self.image_file("original_" + resized) or self.image_file(resized)

    def poster_file(self, show: Mapping[str, Any]) -> Path | None:
        return self._title_art((self.cached(show) or {}).get("poster_file"))

    def backdrop_file(self, show: Mapping[str, Any]) -> Path | None:
        return self._title_art((self.cached(show) or {}).get("backdrop_file"))

    def on_invalidate(self, callback: Callable[[], None]) -> None:
        """Register a queue owner. Notifications run while holding the cache lock."""
        self._invalidate.append(callback)

    def allow_downloads(self, enabled):
        with self.lock:
            self.downloads_enabled = enabled
            if not enabled:
                self._invalidate_requests()

    # Cache cleanup and statistics

    def _invalidate_requests(self) -> None:
        self.epoch += 1
        self.generation += 1
        self.revisions_by_key.clear()
        for cancel in self._invalidate:
            cancel()

    def clear_cache(self) -> None:
        with self.disk_lock:
            # Publish the empty snapshot and its generation together.
            self.meta_path.unlink(missing_ok=True)
            with self.lock:
                self._invalidate_requests()
                self._save_at = None
                self.data = {"version": 1, "shows": {}, "episode_ratings": {}}
            with suppress(FileNotFoundError):
                shutil.rmtree(self.image_dir)

    def cache_info(self) -> dict[str, Any]:
        with self.lock:
            count = len(self.data["shows"])
        files = size = 0
        with suppress(OSError), os.scandir(self.image_dir) as paths:
            for path in paths:
                with suppress(OSError):
                    if path.is_file():
                        size += path.stat().st_size
                        files += 1
        return {"metadata_entries": count, "image_files": files, "image_bytes": size}

def _split_offsets(rows: list[Any]) -> dict[int, int]:
    """Only join complete, consecutive local seasons in the scanner's playback order."""
    offsets: dict[int, int] = {}
    season = 0
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or type(row.get("season")) is not int or type(row.get("episode")) is not int:
            return {}
        if row.get("season") == season + 1:
            season += 1
            offsets[season] = index
        if not season or row.get("season") != season or row.get("episode") != index - offsets[season] + 1:
            return {}
    return offsets if season > 1 else {}

class EpisodeCache:
    def __init__(self, cache: MetadataCache):
        self.cache = cache
        self._split_rows: list[Any] | None = None
        self._offsets: dict[int, int] = {}

    def split_offsets_locked(self, key: str, show: Mapping[str, Any]) -> dict[int, int]:
        # A release can split a single TMDB season across several local tabs.
        details = self.cache.data["shows"].get(key) or self.cache.other_language_entry(key)
        if not isinstance(details, dict) or type(details.get("seasons")) is not int or details["seasons"] != 1:
            return {}
        rows = show.get("episodes")
        if not isinstance(rows, list) or type(details.get("episodes")) is not int or len(rows) != details["episodes"]:
            return {}
        # Catalog revisions replace the episode list. Validate once for all fields in a card.
        if self._split_rows is not rows:
            self._split_rows = rows
            self._offsets = _split_offsets(rows)
        return self._offsets

    def rating_entry_locked(self, key: str) -> dict[str, Any] | None:
        ratings = self.cache.data.get("episode_ratings")
        entry = ratings.get(key) if isinstance(ratings, dict) else None
        return entry if isinstance(entry, dict) else None

    def rating_season_locked(self, key: str, season: int) -> dict[str, Any] | None:
        entry = self.rating_entry_locked(key)
        seasons = entry.get("seasons") if isinstance(entry, dict) else None
        item = seasons.get(str(int(season))) if isinstance(seasons, dict) else None
        return item if isinstance(item, dict) else None

    def rating_needs_refresh_locked(self, key: str, season: int, now: float, local: tuple[int, ...]) -> bool:
        item = self.rating_season_locked(key, season)
        if item is None:
            return True
        # Legacy entries need a refresh to populate missing titles and stills.
        if not item.get("titles_checked"):
            return True
        # A cached title alone does not mean we requested a still or fallback rating.
        checked = item.get("local_episodes")
        if local and (not isinstance(checked, list) or not set(local).issubset(n for n in checked if type(n) is int)):
            return True
        if item.get("source") == "tmdb":
            return now >= parse_float(item.get("retry_at"))
        if item.get("source") != "omdb" or not item.get("stills_checked"):
            return True
        return not (0 <= now - parse_float(item.get("updated")) <= CACHE_TTL)

    def tmdb_id_for(self, key: str, show: Mapping[str, Any] | None = None) -> int:
        if show and show.get("tmdb_ref"):
            category, number = show["tmdb_ref"].split(":")
            return int(number) if category == "tv" else 0
        with self.cache.lock:
            for entry in (self.cache.data["shows"].get(key), self.rating_entry_locked(key)):
                if isinstance(entry, dict) and (tmdb_id := parse_int(entry.get("tmdb_id"))) > 0:
                    return tmdb_id
        mapping = self.cache.mapping_for(show) if show is not None else None
        return max(0, parse_int((mapping or {}).get("tmdb_id")))

    def _episode(self, show: Mapping[str, Any], season: Any, episode: Any) -> dict[str, Any]:
        """Snapshot one episode under the cache lock, falling back only for absent seasons."""
        if not isinstance(show, dict) or isinstance(season, bool) or isinstance(episode, bool):
            return {}
        key = self.cache.cache_key(show)
        season_number, episode_number = parse_int(season, -1), parse_int(episode, 0)
        if not key or season_number < 0 or episode_number <= 0:
            return {}
        with self.cache.lock:
            if season_number > 1:
                offsets = self.split_offsets_locked(key, show)
                if season_number in offsets:
                    absolute = offsets[season_number] + episode_number
                    if absolute > offsets.get(season_number + 1, len(show["episodes"])):
                        return {}
                    season_number, episode_number = 1, absolute
            item = self.rating_season_locked(key, season_number) or self.rating_season_locked(
                self.cache.other_language_key(key), season_number)
            episodes = item.get("episodes") if item else None
            raw = episodes.get(str(episode_number)) if isinstance(episodes, dict) else None
            return raw.copy() if isinstance(raw, dict) else {}

    def episode_rating(self, show: Mapping[str, Any], season: Any, episode: Any) -> EpisodeRating | None:
        raw = self._episode(show, season, episode)
        rating = parse_float(raw.get("rating"), -1.0)
        if not 0 < rating <= 10:
            return None
        return {
            "rating": round(rating, 1),
            "votes": max(0, parse_int(raw.get("votes"), 0)),
            "source": str(raw.get("source") or "TMDB"),
        }

    def episode_title(self, show: Mapping[str, Any], season: Any, episode: Any) -> str:
        return _clean_title(self._episode(show, season, episode).get("title"))

    def still_file(self, show: Mapping[str, Any], season: Any, episode: Any) -> Path | None:
        return self.cache.image_file(self._episode(show, season, episode).get("still"))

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
