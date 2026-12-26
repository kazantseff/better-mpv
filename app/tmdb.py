"""Coordinate title lookup, artwork downloads and background metadata refreshes."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from metadata.artwork import Artwork
from metadata.cache import MetadataCache
from metadata.episode_cache import EpisodeCache
from metadata.episodes import EpisodeQueue
from metadata.models import CachedMetadata, EpisodeRating, ShowMetadata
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
from metadata.refresh import ShowRefresh
from metadata.search import TitleLookup
from metadata.season_source import SeasonSource
from metadata.show_source import ShowSource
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

    def allow_downloads(self, enabled):
        return self.cache.allow_downloads(enabled)

    def cache_info(self) -> dict[str, Any]:
        return self.cache.cache_info()

    def cache_key(self, show: Mapping[str, Any]) -> str:
        return self.cache.cache_key(show)

    def cached(self, show: Mapping[str, Any]) -> CachedMetadata | None:
        return self.cache.cached(show)

    def clear_cache(self) -> None:
        return self.cache.clear_cache()

    def set_language(self, code: str) -> None:
        return self.cache.set_language(code)

    def needs_refresh(self, show: Mapping[str, Any], now: float | None = None) -> bool:
        return self.cache.needs_refresh(show, now)

    def poster_file(self, show: Mapping[str, Any]) -> Path | None:
        return self.cache.poster_file(show)

    def backdrop_file(self, show: Mapping[str, Any]) -> Path | None:
        return self.cache.backdrop_file(show)

    def revisions(self) -> tuple[int, dict[str, int]]:
        return self.cache.revisions()

    def episode_title(self, show: Mapping[str, Any], season: Any, episode: Any) -> str:
        return self.episodes.episode_title(show, season, episode)

    def episode_rating(self, show: Mapping[str, Any], season: Any, episode: Any) -> EpisodeRating | None:
        return self.episodes.episode_rating(show, season, episode)

    def still_file(self, show: Mapping[str, Any], season: Any, episode: Any) -> Path | None:
        return self.episodes.still_file(show, season, episode)

    def suggest_titles(self, kind, query, cancelled):
        return self.lookup.suggest_titles(kind, query, cancelled)

    def series_id(self, show):
        return self.lookup.series_id(show)

    def upcoming(self, series_id, today):
        return self.lookup.upcoming(series_id, today)

    def _fetch_details(self, tmdb_id: int, token: str, category="tv") -> dict[str, Any] | None:
        return self.lookup.fetch_details(tmdb_id, token, category)

    def request_episode_ratings(
        self, show: Mapping[str, Any], seasons: Any, *, priority: bool = False, force: bool = False
    ) -> bool:
        return self.ratings.request_episode_ratings(show, seasons, priority=priority, force=force)

    def ensure_show(
        self, show: Mapping[str, Any], force: bool = False, *, epoch: int | None = None
    ) -> dict[str, Any] | None:
        return self.refresh.ensure_show(show, force, epoch=epoch)

    def prefetch(self, shows: Sequence[Mapping[str, Any]], *, expected_epoch: int | None = None) -> bool:
        return self.refresh.prefetch(shows, expected_epoch=expected_epoch)

    def _download_image(self, url: str, filename: str, epoch: int) -> bool:
        return self.artwork.download_image(url, filename, epoch)

    def pick_poster(self, url, ref, epoch, online):
        return self.artwork.pick_poster(url, ref, epoch, online)

    @staticmethod
    def _request_json(url: str, headers: dict[str, str] | None = None, timeout: float = 8.0) -> Any:
        return http_json(url, headers, timeout=timeout) if headers else http_json(url, timeout=timeout)

    def _fetch_metadata(self, show: Mapping[str, Any], epoch: int) -> ShowMetadata | None:
        return self.shows.fetch(show, epoch)
