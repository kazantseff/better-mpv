"""Coordinate title lookup, artwork downloads and background metadata refreshes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from metadata.cache import EpisodeCache, MetadataCache
from metadata.episodes import EpisodeQueue
from metadata.providers import (
    CACHE_TTL,
    IMAGE_BASE,
    TMDB_BASE,
    ProviderError,
    _download_file,
    http_json,
    probe_providers,
    read_env_value,
    read_omdb_key,
    read_token_file,
)
from metadata.refresh import Artwork, ShowRefresh, ShowSource
from metadata.search import TitleLookup
from metadata.season_source import SeasonSource
from metadata.titles import (
    normalize_title,
    title_score,
)

__all__ = [
    "normalize_title",
    "MetadataService",
    "ProviderError",
    "TMDB_BASE",
    "IMAGE_BASE",
    "CACHE_TTL",
    "probe_providers",
    "read_env_value",
    "read_omdb_key",
    "http_json",
    "title_score",
]


class MetadataService:
    """Wire provider clients and independent queues to one revisioned cache."""

    def __init__(self, settings: dict[str, Any], timeout: float = 8.0):
        self.cache = MetadataCache(settings, timeout)
        self.artwork = Artwork(self.cache, lambda url, path: _download_file(url, path))
        self.episodes = EpisodeCache(self.cache)
        self.lookup = TitleLookup(self.cache, lambda: self._token(), self._request_json)
        self.source = SeasonSource(
            self.cache,
            self.episodes,
            lambda: self._token(),
            lambda: self._omdb_key(),
            self._request_json,
            lambda url, name, epoch: self._download_image(url, name, epoch),
        )
        self.ratings = EpisodeQueue(self.cache, self.episodes, self.source)
        self.shows = ShowSource(self.cache, self.lookup, self.artwork, lambda: self._token())
        self.refresh = ShowRefresh(
            self.cache,
            lambda: self._token(),
            lambda show, epoch: self._fetch_metadata(show, epoch),
            self.ratings.activate,
        )

        # Bind the public operations once. Mutable state stays on its owner.
        self._download_image = self.artwork.download_image
        self.pick_poster = self.artwork.pick_poster
        self.allow_downloads = self.cache.allow_downloads
        self.backdrop_file = self.cache.backdrop_file
        self.cache_info = self.cache.cache_info
        self.cache_key = self.cache.cache_key
        self.cached = self.cache.cached
        self.clear_cache = self.cache.clear_cache
        self.needs_refresh = self.cache.needs_refresh
        self.poster_file = self.cache.poster_file
        self.revisions = self.cache.revisions
        self.set_language = self.cache.set_language
        self.episode_rating = self.episodes.episode_rating
        self.episode_title = self.episodes.episode_title
        self.still_file = self.episodes.still_file
        self._fetch_details = self.lookup.fetch_details
        self.series_id = self.lookup.series_id
        self.suggest_titles = self.lookup.suggest_titles
        self.upcoming = self.lookup.upcoming
        self.request_episode_ratings = self.ratings.request_episode_ratings
        self.ensure_show = self.refresh.ensure_show
        self.prefetch = self.refresh.prefetch
        self._fetch_metadata = self.shows.fetch

    def is_fetching(self) -> bool:
        with self.cache.lock:
            return self.refresh.busy() or self.ratings.busy()

    def _token(self) -> str:
        return read_token_file(self.cache.token_file)

    def _omdb_key(self) -> str:
        return read_omdb_key(self.cache.token_file)

    @property
    def last_error(self) -> str | None:
        return self.cache.last_error

    @last_error.setter
    def last_error(self, value: str | None):
        self.cache.last_error = value

    @property
    def cache_epoch(self) -> int:
        return self.cache.cache_epoch

    @property
    def generation(self) -> int:
        return self.cache.generation

    @property
    def language(self) -> str:
        return self.cache.language

    @property
    def locale(self) -> str:
        return self.cache.locale

    @property
    def meta_path(self) -> Path:
        return self.cache.meta_path

    @property
    def image_dir(self) -> Path:
        return self.cache.image_dir

    @property
    def cache_dir(self) -> Path:
        return self.cache.cache_dir

    @property
    def settings(self) -> dict[str, Any]:
        return self.cache.settings

    @property
    def _downloads(self) -> bool:
        return self.cache.downloads_enabled

    @staticmethod
    def _request_json(url: str, headers: dict[str, str] | None = None, timeout: float = 8.0) -> Any:
        return http_json(url, headers, timeout=timeout) if headers else http_json(url, timeout=timeout)
