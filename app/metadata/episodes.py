"""Manage pending, prioritized and in-flight season requests."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Mapping
from typing import Any

from config import parse_int
from metadata.cache import MetadataCache
from metadata.episode_cache import EpisodeCache
from metadata.models import PendingSeasons, SeasonRequest, SeasonResult
from metadata.providers import (
    RATING_RETRY_AFTER_FAILURE,
)
from metadata.season_source import SeasonSource


class EpisodeQueue:
    def __init__(self, cache: MetadataCache, episodes: EpisodeCache, source: SeasonSource):
        self.cache = cache
        self.episodes = episodes
        self.source = source
        self._rating_queue: OrderedDict[tuple[str, int], SeasonRequest] = OrderedDict()
        self._rating_worker: threading.Thread | None = None
        self._rating_fetching: set[tuple[str, int]] = set()
        self._rating_failed: dict[tuple[str, int], float] = {}
        self._rating_pending: dict[str, PendingSeasons] = {}
        cache.on_invalidate(self.cancel)

    def cancel(self, reset: bool) -> None:
        self._rating_queue.clear()
        self._rating_pending.clear()
        if reset:
            self._rating_fetching.clear()
            self._rating_failed.clear()

    def busy(self) -> bool:
        with self.cache.lock:
            return bool(
                self._rating_queue
                or self._rating_fetching
                or self._rating_worker
                and self._rating_worker.is_alive()
            )

    @staticmethod
    def _season_list(seasons: Any) -> list[int]:
        if isinstance(seasons, (int, float, str)):
            seasons = [seasons]
        result: list[int] = []
        for value in seasons or []:
            if isinstance(value, bool):
                continue
            try:
                season = int(value)
            except (TypeError, ValueError):
                continue
            if season < 0 or season in result:
                continue
            result.append(season)
        return result

    @staticmethod
    def _local_episode_map(show: Mapping[str, Any]) -> dict[int, list[int]]:
        result: dict[int, list[int]] = {}
        for episode in show.get("episodes") or []:
            if not isinstance(episode, dict):
                continue
            try:
                season = int(episode.get("season") or 0)
                episode_number = int(episode.get("episode") or 0)
            except (TypeError, ValueError):
                continue
            if season < 0 or episode_number <= 0:
                continue
            numbers = result.setdefault(season, [])
            if episode_number not in numbers:
                numbers.append(episode_number)
        return result

    def request_episode_ratings(
        self,
        show: Mapping[str, Any],
        seasons: Any,
        *,
        priority: bool = False,
        force: bool = False,
    ) -> bool:
        """Queue season ratings with TMDB as the fallback for IMDb data from OMDb."""
        if not isinstance(show, dict) or show.get("tmdb_ref", "").startswith("movie:"):
            return False
        if not self.cache.downloads_enabled:
            return False
        key = self.cache.cache_key(show)
        seasons_list = self._season_list(seasons)
        if not key or not seasons_list:
            return False
        if not self.source.omdb_key() and not self.source.token():
            return False
        tmdb_id = self.episodes.tmdb_id_for(key, show)
        local_map = self._local_episode_map(show)
        title = self.episodes.show_title_for_ratings(key, show)
        now = time.time()
        with self.cache.lock:
            if tmdb_id <= 0:
                pending = self._rating_pending.setdefault(key, PendingSeasons(title))
                pending.seasons.update(seasons_list)
                pending.title = pending.title or title
                episodes = pending.episodes
                for season in seasons_list:
                    if local_map.get(season):
                        episodes[season] = list(local_map[season])
                return False
            return self._queue_ratings_locked(
                key,
                tmdb_id,
                seasons_list,
                now=now,
                priority=priority,
                force=force,
                local_map=local_map,
                title=title,
            )

    def _queue_ratings_locked(
        self,
        key: str,
        tmdb_id: int,
        seasons: list[int],
        *,
        now: float,
        priority: bool = False,
        force: bool = False,
        local_map: dict[int, list[int]] | None = None,
        title: str = "",
    ) -> bool:
        queued = False
        local_map = local_map or {}
        for raw_season in seasons:
            season = int(raw_season)
            if not force:
                if not self.episodes.rating_needs_refresh_locked(key, season, now):
                    continue
                if now - self._rating_failed.get((key, season), 0.0) < RATING_RETRY_AFTER_FAILURE:
                    continue
            if (key, season) in self._rating_fetching:
                continue
            token_key = (key, season)
            self._rating_queue[token_key] = SeasonRequest(tmdb_id, tuple(local_map.get(season, ())), title)
            if priority:
                self._rating_queue.move_to_end(token_key, last=False)
            queued = True
        if queued and (self._rating_worker is None or not self._rating_worker.is_alive()):
            self._rating_worker = threading.Thread(
                target=self._rating_worker_main,
                name="tmdb-ratings",
                daemon=True,
            )
            self._rating_worker.start()
        return queued

    def activate(self, key: str, tmdb_id: Any) -> None:
        resolved = parse_int(tmdb_id, 0)
        if resolved <= 0:
            return
        with self.cache.lock:
            pending = self._rating_pending.pop(key, None)
            if pending is None:
                return
            seasons = sorted(pending.seasons)
            if not seasons:
                return
            local_map = pending.episodes
            title = pending.title
            if not title:
                entry = self.cache.data["shows"].get(key)
                if isinstance(entry, dict):
                    title = str(entry.get("original_title") or entry.get("title") or "").strip()
            self._queue_ratings_locked(
                key,
                resolved,
                seasons,
                now=time.time(),
                local_map=local_map,
                title=title,
            )

    def _rating_worker_main(self) -> None:
        while True:
            with self.cache.lock:
                if not self._rating_queue:
                    self._rating_worker = None
                    return
                (key, season), meta = self._rating_queue.popitem(last=False)
                if (key, season) in self._rating_fetching:
                    continue
                self._rating_fetching.add((key, season))
                epoch = self.cache.epoch
            result = None
            try:
                result = self.source.fetch(key, season, meta, epoch)
            except Exception as exc:  # noqa: BLE001
                self.cache.last_error = type(exc).__name__
                result = None
            self._store_episode_ratings(key, season, meta, result, epoch)

    def _store_episode_ratings(
        self,
        key: str,
        season: int,
        meta: SeasonRequest,
        result: SeasonResult | None,
        epoch: int,
    ) -> bool:
        with self.cache.disk_lock:
            with self.cache.lock:
                self._rating_fetching.discard((key, season))
                if self.cache.epoch != epoch:
                    return False
                if result is None:
                    self._rating_failed[(key, season)] = time.time()
                    if not self.cache.last_error:
                        self.cache.last_error = "ratings_failed"
                    return False
                ratings = self.cache.data.setdefault("episode_ratings", {})
                if not isinstance(ratings, dict):
                    ratings = {}
                    self.cache.data["episode_ratings"] = ratings
                show_ratings = ratings.get(key)
                if not isinstance(show_ratings, dict):
                    show_ratings = {}
                    ratings[key] = show_ratings
                seasons = show_ratings.get("seasons")
                if not isinstance(seasons, dict):
                    seasons = {}
                    show_ratings["seasons"] = seasons
                tmdb_id = meta.tmdb_id
                if tmdb_id > 0:
                    show_ratings["tmdb_id"] = tmdb_id
                imdb_id = self.source.valid_imdb_id(result.get("imdb_id"))
                if imdb_id:
                    show_ratings["imdb_id"] = imdb_id
                source = str(result.get("source") or "omdb")
                season_entry: dict[str, Any] = {
                    "updated": int(result.get("updated") or time.time()),
                    "source": source,
                    "stills_checked": bool(result.get("stills_checked")),
                    "titles_checked": bool(result.get("titles_checked")),
                    "episodes": result.get("episodes") or {},
                }
                if source == "tmdb":
                    season_entry["retry_at"] = int(time.time() + RATING_RETRY_AFTER_FAILURE)
                seasons[str(int(season))] = season_entry
                self._rating_failed.pop((key, season), None)
                snapshot = self.cache.publish_locked(key)
            self.cache.save_meta(snapshot)
            return True
