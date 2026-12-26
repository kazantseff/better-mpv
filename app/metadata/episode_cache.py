"""Read cached episode details, including localized fallbacks and refresh policy."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from config import parse_float, parse_int
from metadata.cache import MetadataCache
from metadata.models import EpisodeRating
from metadata.providers import (
    CACHE_TTL,
)
from metadata.titles import (
    _clean_title,
)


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
