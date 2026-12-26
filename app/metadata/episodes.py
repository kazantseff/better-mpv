from __future__ import annotations

import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from config import parse_float, parse_int
from metadata.cache import MetadataCache
from metadata.models import EpisodeRating
from metadata.providers import (
    CACHE_TTL,
    IMAGE_BASE,
    OMDB_BASE,
    RATING_RETRY_AFTER_FAILURE,
    TMDB_BASE,
    ProviderError,
    read_omdb_key,
)
from metadata.titles import (
    _clean_title,
)


class EpisodeMetadata(MetadataCache, ABC):
    """Queue and merge per-season data using the shared cache epoch."""

    @staticmethod
    @abstractmethod
    def _request_json(url: str, headers: dict[str, str] | None = None, timeout: float = 8.0) -> Any: ...

    @abstractmethod
    def _download_image(self, url: str, filename: str, epoch: int) -> bool: ...

    def _rating_entry_locked(self, key: str) -> dict[str, Any] | None:
        ratings = self._meta.get("episode_ratings")
        entry = ratings.get(key) if isinstance(ratings, dict) else None
        return entry if isinstance(entry, dict) else None

    def _rating_season_locked(self, key: str, season: int) -> dict[str, Any] | None:
        entry = self._rating_entry_locked(key)
        seasons = entry.get("seasons") if isinstance(entry, dict) else None
        item = seasons.get(str(int(season))) if isinstance(seasons, dict) else None
        return item if isinstance(item, dict) else None

    def _omdb_key(self) -> str:
        return read_omdb_key(self.token_file)

    def _rating_needs_refresh_locked(self, key: str, season: int, now: float) -> bool:
        item = self._rating_season_locked(key, season)
        if item is None:
            return True
        source = str(item.get("source") or "")
        if source == "tmdb":
            # Резервные оценки TMDB: старый кэш без названий обновим один раз,
            # затем пробуем OMDb снова после бэкоффа.
            if not item.get("titles_checked"):
                return True
            return now >= parse_float(item.get("retry_at"), 0.0)
        if source != "omdb":
            return True
        if not item.get("stills_checked"):
            # Старый кэш без миниатюр — обновим один раз.
            return True
        if not item.get("titles_checked"):
            # Старый кэш без названий серий — обновим один раз.
            return True
        updated = parse_float(item.get("updated"), 0.0)
        return not (0 <= now - updated <= CACHE_TTL)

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

    def _tmdb_id_for(self, key: str, show: dict[str, Any] | None = None) -> int:
        if show and show.get("tmdb_ref"):
            category, number = show["tmdb_ref"].split(":")
            return int(number) if category == "tv" else 0
        with self._lock:
            show_entry = self._meta["shows"].get(key)
            if isinstance(show_entry, dict):
                tmdb_id = parse_int(show_entry.get("tmdb_id"), 0)
                if tmdb_id > 0:
                    return tmdb_id
            entry = self._rating_entry_locked(key)
            tmdb_id = parse_int(entry.get("tmdb_id"), 0) if entry else 0
            if tmdb_id > 0:
                return tmdb_id
        if show is not None:
            mapping = self._mapping_for(show) or {}
            tmdb_id = parse_int(mapping.get("tmdb_id"), 0)
            if tmdb_id > 0:
                return tmdb_id
        return 0

    def episode_rating(self, show: dict[str, Any], season: Any, episode: Any) -> EpisodeRating | None:
        """Оценка эпизода из кэша TMDB: {"rating": 8.4, "votes": 1200} или None."""
        if not isinstance(show, dict):
            return None
        key = self.cache_key(show)
        if not key:
            return None
        if isinstance(season, bool) or isinstance(episode, bool):
            return None
        season_number = parse_int(season, -1)
        episode_number = parse_int(episode, 0)
        if season_number < 0 or episode_number <= 0:
            return None
        with self._lock:
            item = self._rating_season_locked(key, season_number) or self._rating_season_locked(
                self._other_language_key(key), season_number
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

    def episode_title(self, show: dict[str, Any], season: Any, episode: Any) -> str:
        """Название эпизода из кэша TMDB/OMDb (без сетевых запросов)."""
        if not isinstance(show, dict):
            return ""
        key = self.cache_key(show)
        if not key:
            return ""
        if isinstance(season, bool) or isinstance(episode, bool):
            return ""
        season_number = parse_int(season, -1)
        episode_number = parse_int(episode, 0)
        if season_number < 0 or episode_number <= 0:
            return ""
        with self._lock:
            item = self._rating_season_locked(key, season_number) or self._rating_season_locked(
                self._other_language_key(key), season_number
            )
            episodes = item.get("episodes") if isinstance(item, dict) else None
            raw = episodes.get(str(episode_number)) if isinstance(episodes, dict) else None
            title = raw.get("title") if isinstance(raw, dict) else ""
        return _clean_title(title)

    def still_file(self, show: dict[str, Any], season: Any, episode: Any) -> Path | None:
        """Файл миниатюры (кадра) эпизода из кэша TMDB, если он уже скачан."""
        if not isinstance(show, dict):
            return None
        key = self.cache_key(show)
        if not key:
            return None
        if isinstance(season, bool) or isinstance(episode, bool):
            return None
        season_number = parse_int(season, -1)
        episode_number = parse_int(episode, 0)
        if season_number < 0 or episode_number <= 0:
            return None
        with self._lock:
            item = self._rating_season_locked(key, season_number) or self._rating_season_locked(
                self._other_language_key(key), season_number
            )
            episodes = item.get("episodes") if isinstance(item, dict) else None
            raw = episodes.get(str(episode_number)) if isinstance(episodes, dict) else None
            filename = os.path.basename(str(raw.get("still") or "")) if isinstance(raw, dict) else ""
        if not filename or "\x00" in filename:
            return None
        path = self.image_dir / filename
        return path if path.is_file() else None

    @staticmethod
    def _local_episode_map(show: dict[str, Any]) -> dict[int, list[int]]:
        result: dict[int, list[int]] = {}
        for ep in show.get("episodes") or []:
            if not isinstance(ep, dict):
                continue
            try:
                season = int(ep.get("season") or 0)
                episode = int(ep.get("episode") or 0)
            except (TypeError, ValueError):
                continue
            if season < 0 or episode <= 0:
                continue
            numbers = result.setdefault(season, [])
            if episode not in numbers:
                numbers.append(episode)
        return result

    @staticmethod
    def _valid_imdb_id(value: Any) -> str:
        text = str(value or "").strip()
        if len(text) > 2 and text[:2] == "tt" and text[2:].isdigit():
            return text
        return ""

    def _show_title_for_ratings(self, key: str, show: dict[str, Any] | None = None) -> str:
        with self._lock:
            entry = self._meta["shows"].get(key)
            if isinstance(entry, dict):
                title = str(entry.get("original_title") or entry.get("title") or "").strip()
                if title:
                    return title
        if show is not None:
            return str(show.get("title") or show.get("folder") or "").strip()
        return ""

    def request_episode_ratings(
        self,
        show: dict[str, Any],
        seasons: Any,
        *,
        priority: bool = False,
        force: bool = False,
    ) -> bool:
        """Поставить сезоны в фоновую очередь оценок (OMDb/IMDb, резервно TMDB)."""
        if not isinstance(show, dict) or show.get("tmdb_ref", "").startswith("movie:"):
            return False
        if not self._downloads:
            return False
        key = self.cache_key(show)
        seasons_list = self._season_list(seasons)
        if not key or not seasons_list:
            return False
        if not self._omdb_key() and not self._token():
            return False
        tmdb_id = self._tmdb_id_for(key, show)
        local_map = self._local_episode_map(show)
        title = self._show_title_for_ratings(key, show)
        now = time.time()
        with self._lock:
            if tmdb_id <= 0:
                pending = self._rating_pending.get(key)
                if not isinstance(pending, dict):
                    pending = {"seasons": set(), "episodes": {}, "title": title}
                    self._rating_pending[key] = pending
                pending.setdefault("seasons", set()).update(seasons_list)
                if title and not pending.get("title"):
                    pending["title"] = title
                episodes = pending.setdefault("episodes", {})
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
                if not self._rating_needs_refresh_locked(key, season, now):
                    continue
                if now - self._rating_failed.get((key, season), 0.0) < RATING_RETRY_AFTER_FAILURE:
                    continue
            if (key, season) in self._rating_fetching:
                continue
            token_key = (key, season)
            self._rating_queue[token_key] = {
                "tmdb_id": int(tmdb_id),
                "local_episodes": list(local_map.get(season) or []),
                "title": title,
            }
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

    def _activate_pending_ratings(self, key: str, tmdb_id: Any) -> None:
        resolved = parse_int(tmdb_id, 0)
        if resolved <= 0:
            return
        with self._lock:
            pending = self._rating_pending.pop(key, None)
            if not isinstance(pending, dict):
                return
            seasons = sorted(pending.get("seasons") or [])
            if not seasons:
                return
            local_map = pending.get("episodes") or {}
            title = str(pending.get("title") or "")
            if not title:
                entry = self._meta["shows"].get(key)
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
            with self._lock:
                if not self._rating_queue:
                    self._rating_worker = None
                    return
                (key, season), meta = self._rating_queue.popitem(last=False)
                if (key, season) in self._rating_fetching:
                    continue
                self._rating_fetching.add((key, season))
                epoch = self._epoch
            result = None
            try:
                result = self._fetch_combined_episode_ratings(key, season, meta, epoch)
            except Exception as exc:  # noqa: BLE001
                self.last_error = type(exc).__name__
                result = None
            self._store_episode_ratings(key, season, meta, result, epoch)

    def _resolve_imdb_id(self, key: str, tmdb_id: int, title: str, token_tmdb: str, omdb_key: str) -> str:
        with self._lock:
            entry = self._rating_entry_locked(key)
            cached = self._valid_imdb_id(entry.get("imdb_id")) if entry else ""
        if cached:
            return cached
        if tmdb_id > 0 and token_tmdb:
            try:
                data = self._request_json(
                    f"{TMDB_BASE}/tv/{int(tmdb_id)}/external_ids",
                    {"Authorization": "Bearer " + token_tmdb},
                    timeout=self.timeout,
                )
            except ProviderError:
                data = None
            if isinstance(data, dict):
                imdb = self._valid_imdb_id(data.get("imdb_id"))
                if imdb:
                    return imdb
        if omdb_key and title:
            params = urllib.parse.urlencode({"apikey": omdb_key, "t": title, "type": "series"})
            try:
                data = self._request_json(OMDB_BASE + "?" + params, timeout=self.timeout)
            except ProviderError:
                data = None
            if isinstance(data, dict) and str(data.get("Response")).lower() == "true":
                imdb = self._valid_imdb_id(data.get("imdbID"))
                if imdb:
                    return imdb
        return ""

    def _fetch_omdb_ratings(self, imdb_id: str, season: int, omdb_key: str) -> dict[str, Any] | None:
        params = urllib.parse.urlencode({"apikey": omdb_key, "i": imdb_id, "Season": str(int(season))})
        try:
            data = self._request_json(OMDB_BASE + "?" + params, timeout=self.timeout)
        except ProviderError as exc:
            self.last_error = str(exc)
            return None
        if not isinstance(data, dict):
            self.last_error = "bad_omdb_payload"
            return None
        if str(data.get("Response")).lower() != "true":
            self.last_error = "omdb: " + str(data.get("Error") or "error")[:80]
            return None
        listed = data.get("Episodes")
        if not isinstance(listed, list):
            self.last_error = "bad_omdb_payload"
            return None
        episodes: dict[str, dict[str, Any]] = {}
        unrated: list[int] = []
        for item in listed:
            if not isinstance(item, dict):
                continue
            try:
                number = int(str(item.get("Episode") or "").strip())
            except (TypeError, ValueError):
                continue
            if number <= 0:
                continue
            entry: dict[str, Any] = {}
            title = _clean_title(item.get("Title"))
            if title:
                entry["title"] = title
            rating = parse_float(str(item.get("imdbRating") or "").replace(",", "."), -1.0)
            if 0 < rating <= 10:
                votes_text = str(item.get("imdbVotes") or "").replace(",", "").strip()
                votes = max(0, parse_int(votes_text, 0)) if votes_text and votes_text.upper() != "N/A" else 0
                entry.update(
                    {
                        "rating": round(rating, 1),
                        "votes": votes,
                        "source": "IMDb",
                    }
                )
            else:
                unrated.append(number)
            if entry:
                episodes[str(number)] = entry
        return {"episodes": episodes, "unrated": unrated}

    def _fetch_episode_ratings(self, tmdb_id: int, season: int, epoch: int) -> dict[str, Any] | None:
        """Данные сезона TMDB: названия серий, резервные оценки и still_path."""
        token = self._token()
        if not token:
            self.last_error = "no_token"
            return None
        params = urllib.parse.urlencode({"language": self.locale})
        url = f"{TMDB_BASE}/tv/{int(tmdb_id)}/season/{int(season)}?{params}"
        try:
            data = self._request_json(url, {"Authorization": "Bearer " + token}, timeout=self.timeout)
        except ProviderError as exc:
            if str(exc) == "HTTP 404":
                # Сезона нет в TMDB (например, другая нумерация) — не долбим API.
                return {"updated": int(time.time()), "episodes": {}}
            self.last_error = str(exc)
            return None
        if epoch != self._epoch:
            return None
        if not isinstance(data, dict) or not isinstance(data.get("episodes"), list):
            self.last_error = "bad_episode_payload"
            return None

        def item_title(item: dict[str, Any]) -> str:
            for field in ("name", "original_name"):
                title = _clean_title(item.get(field))
                if title:
                    return title
            return ""

        raw_episodes = [item for item in data["episodes"] if isinstance(item, dict)]
        titles: dict[int, str] = {}
        for item in raw_episodes:
            number = parse_int(item.get("episode_number"), 0)
            if number > 0:
                titles[number] = item_title(item)
        missing = {
            number
            for item in raw_episodes
            for number in (parse_int(item.get("episode_number"), 0),)
            if number > 0 and "name" in item and not _clean_title(item.get("name")) and not titles.get(number)
        }
        if missing and self.language == "ru":
            # В русской локализации имя может быть пустым — берём английское.
            en_params = urllib.parse.urlencode({"language": "en-US"})
            try:
                en_data = self._request_json(
                    f"{TMDB_BASE}/tv/{int(tmdb_id)}/season/{int(season)}?{en_params}",
                    {"Authorization": "Bearer " + token},
                    timeout=self.timeout,
                )
            except ProviderError:
                en_data = None
            if epoch != self._epoch:
                return None
            if isinstance(en_data, dict) and isinstance(en_data.get("episodes"), list):
                for item in en_data["episodes"]:
                    if not isinstance(item, dict):
                        continue
                    number = parse_int(item.get("episode_number"), 0)
                    if number in missing and not titles.get(number):
                        titles[number] = item_title(item)

        episodes: dict[str, dict[str, Any]] = {}
        for item in raw_episodes:
            number = parse_int(item.get("episode_number"), 0)
            if number <= 0:
                continue
            entry: dict[str, Any] = {"still_path": str(item.get("still_path") or "")}
            title = titles.get(number) or ""
            if title:
                entry["title"] = title
            rating = parse_float(item.get("vote_average"), -1.0)
            votes = max(0, parse_int(item.get("vote_count"), 0))
            if 0 < rating <= 10 and votes > 0:
                entry["rating"] = round(rating, 1)
                entry["votes"] = votes
            episodes[str(number)] = entry
        return {"updated": int(time.time()), "episodes": episodes}

    def _collect_stills(
        self,
        tmdb_id: int,
        season: int,
        episodes: dict[str, Any],
        epoch: int,
        only: list[int] | None = None,
    ) -> dict[str, str]:
        """Скачать недостающие кадры эпизодов (w300) в кэш изображений."""
        if tmdb_id <= 0 or not episodes:
            return {}
        wanted = {int(x) for x in (only or []) if int(x) > 0}
        jobs: list[tuple[str, str, str]] = []
        for raw_number, item in episodes.items():
            if not isinstance(item, dict):
                continue
            still_path = str(item.get("still_path") or "")
            if not still_path.startswith("/"):
                continue
            number = parse_int(raw_number, 0)
            if number <= 0 or (wanted and number not in wanted):
                continue
            filename = f"still_{int(tmdb_id)}_{int(season)}_{number}.jpg"
            jobs.append((str(number), still_path, filename))
        if not jobs:
            return {}
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

        def fetch(job: tuple[str, str, str]) -> tuple[str, str] | None:
            number, still_path, filename = job
            target = self.image_dir / filename
            if not target.is_file():
                if not self._download_image(f"{IMAGE_BASE}/w300{still_path}", filename, epoch):
                    return None
            return number, filename

        result: dict[str, str] = {}
        with ThreadPoolExecutor(max_workers=min(8, len(jobs))) as pool:
            for outcome in pool.map(fetch, jobs):
                if outcome:
                    result[outcome[0]] = outcome[1]
        return result

    def _fetch_combined_episode_ratings(
        self,
        key: str,
        season: int,
        meta: dict[str, Any],
        epoch: int,
    ) -> dict[str, Any] | None:
        token_tmdb = self._token()
        omdb_key = self._omdb_key()
        tmdb_id = parse_int(meta.get("tmdb_id"), 0)
        title = str(meta.get("title") or "")
        local_episodes = [int(x) for x in (meta.get("local_episodes") or []) if int(x) > 0]
        imdb_id = ""
        omdb_result = None
        if omdb_key:
            imdb_id = self._resolve_imdb_id(key, tmdb_id, title, token_tmdb, omdb_key)
            if imdb_id:
                omdb_result = self._fetch_omdb_ratings(imdb_id, season, omdb_key)
        if epoch != self._epoch:
            return None
        tmdb_loaded = False
        tmdb_eps: dict[str, Any] = {}
        if tmdb_id > 0 and token_tmdb:
            tmdb_data = self._fetch_episode_ratings(tmdb_id, season, epoch)
            if epoch != self._epoch:
                return None
            if isinstance(tmdb_data, dict):
                tmdb_loaded = True
                tmdb_eps = tmdb_data.get("episodes") or {}
        stills = self._collect_stills(tmdb_id, season, tmdb_eps, epoch, local_episodes) if tmdb_loaded else {}
        if epoch != self._epoch:
            return None
        stills_checked = bool(tmdb_loaded or not token_tmdb or tmdb_id <= 0)
        titles_checked = bool(tmdb_loaded or not token_tmdb or tmdb_id <= 0)
        if omdb_result is not None:
            episodes: dict[str, dict[str, Any]] = {}
            for raw_number, raw_item in (omdb_result.get("episodes") or {}).items():
                if isinstance(raw_item, dict):
                    episodes[str(raw_number)] = dict(raw_item)
            # Какие серии остались без оценки IMDb: локальные номера сезона,
            # а если их нет — серии, для которых OMDb вернул N/A.
            needed = set(local_episodes) if local_episodes else set(omdb_result.get("unrated") or [])
            for raw_number, item in tmdb_eps.items():
                if not isinstance(item, dict):
                    continue
                number = parse_int(raw_number, 0)
                if number <= 0:
                    continue
                episode_key = str(number)
                entry = episodes.get(episode_key)
                if not isinstance(entry, dict):
                    entry = {}
                title = _clean_title(item.get("title"))
                if title:
                    entry["title"] = title
                current_rating = parse_float(entry.get("rating"), -1.0) if entry else -1.0
                if not (0 < current_rating <= 10) and number in needed and item.get("rating"):
                    entry.update(
                        {
                            "rating": item["rating"],
                            "votes": int(item.get("votes") or 0),
                            "source": "TMDB",
                        }
                    )
                if entry:
                    episodes[episode_key] = entry
            for number, filename in stills.items():
                entry = episodes.get(str(number))
                if not isinstance(entry, dict):
                    entry = {}
                    episodes[str(number)] = entry
                entry["still"] = filename
            return {
                "updated": int(time.time()),
                "episodes": episodes,
                "source": "omdb",
                "imdb_id": imdb_id,
                "stills_checked": stills_checked,
                "titles_checked": titles_checked,
            }
        if tmdb_loaded:
            episodes = {}
            for number, item in tmdb_eps.items():
                if not isinstance(item, dict):
                    continue
                entry: dict[str, Any] = {}
                title = _clean_title(item.get("title"))
                if title:
                    entry["title"] = title
                if item.get("rating"):
                    entry.update(rating=item["rating"], votes=int(item.get("votes") or 0), source="TMDB")
                if number in stills:
                    entry["still"] = stills[number]
                if entry:
                    episodes[str(number)] = entry
            if episodes:
                return {
                    "updated": int(time.time()),
                    "episodes": episodes,
                    "source": "tmdb",
                    "imdb_id": imdb_id,
                    "stills_checked": True,
                    "titles_checked": True,
                }
        if not omdb_key and not token_tmdb:
            self.last_error = "no_token"
        return None

    def _store_episode_ratings(
        self,
        key: str,
        season: int,
        meta: dict[str, Any],
        result: dict[str, Any] | None,
        epoch: int,
    ) -> bool:
        with self._disk_lock:
            with self._lock:
                self._rating_fetching.discard((key, season))
                if self._epoch != epoch:
                    return False
                if result is None:
                    self._rating_failed[(key, season)] = time.time()
                    if not self.last_error:
                        self.last_error = "ratings_failed"
                    return False
                ratings = self._meta.setdefault("episode_ratings", {})
                if not isinstance(ratings, dict):
                    ratings = {}
                    self._meta["episode_ratings"] = ratings
                show_ratings = ratings.get(key)
                if not isinstance(show_ratings, dict):
                    show_ratings = {}
                    ratings[key] = show_ratings
                seasons = show_ratings.get("seasons")
                if not isinstance(seasons, dict):
                    seasons = {}
                    show_ratings["seasons"] = seasons
                tmdb_id = parse_int(meta.get("tmdb_id"), 0)
                if tmdb_id > 0:
                    show_ratings["tmdb_id"] = tmdb_id
                imdb_id = self._valid_imdb_id(result.get("imdb_id"))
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
                self.generation += 1
                self._revisions[key] = self.generation
                snapshot = {
                    "version": 1,
                    "shows": self._meta["shows"].copy(),
                    "episode_ratings": self._meta["episode_ratings"].copy(),
                }
            self._save_meta(snapshot)
            return True
