"""Fetch, merge and queue season metadata and artwork."""

import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, cast

from config import parse_float, parse_int
from metadata import EpisodeDetails, PendingSeasons, SeasonRequest, SeasonResult, _clean_title
from metadata.cache import EpisodeCache, MetadataCache
from metadata.providers import IMAGE_BASE, OMDB_BASE, RATING_RETRY_AFTER_FAILURE, TMDB_BASE, ProviderError

@dataclass(eq=False)
class SeasonSource:
    cache: MetadataCache
    episodes: EpisodeCache
    token: Callable[[], str]
    omdb_key: Callable[[], str]
    _request_json: Callable[..., Any]
    _download_image: Callable[[str, str, int], bool]

    @staticmethod
    def valid_imdb_id(value: Any) -> str:
        text = str(value or "").strip()
        if len(text) > 2 and text[:2] == "tt" and text[2:].isdigit():
            return text
        return ""

    def _resolve_imdb_id(self, key: str, tmdb_id: int, title: str, token_tmdb: str, omdb_key: str) -> str:
        with self.cache.lock:
            entry = self.episodes.rating_entry_locked(key)
            cached = self.valid_imdb_id(entry.get("imdb_id")) if entry else ""
        if cached:
            return cached
        if tmdb_id > 0 and token_tmdb:
            try:
                data = self._request_json(f"{TMDB_BASE}/tv/{int(tmdb_id)}/external_ids",
                                          {"Authorization": "Bearer " + token_tmdb}, timeout=self.cache.timeout)
            except ProviderError:
                data = None
            if isinstance(data, dict):
                imdb = self.valid_imdb_id(data.get("imdb_id"))
                if imdb:
                    return imdb
        if omdb_key and title:
            params = urllib.parse.urlencode({"apikey": omdb_key, "t": title, "type": "series"})
            try:
                data = self._request_json(OMDB_BASE + "?" + params, timeout=self.cache.timeout)
            except ProviderError:
                data = None
            if isinstance(data, dict) and str(data.get("Response")).lower() == "true":
                imdb = self.valid_imdb_id(data.get("imdbID"))
                if imdb:
                    return imdb
        return ""

    def _fetch_omdb_ratings(self, imdb_id: str, season: int, omdb_key: str) -> dict[str, Any] | None:
        params = urllib.parse.urlencode({"apikey": omdb_key, "i": imdb_id, "Season": str(int(season))})
        try:
            data = self._request_json(OMDB_BASE + "?" + params, timeout=self.cache.timeout)
        except ProviderError as exc:
            self.cache.last_error = str(exc)
            return None
        if not isinstance(data, dict):
            self.cache.last_error = "bad_omdb_payload"
            return None
        if str(data.get("Response")).lower() != "true":
            self.cache.last_error = "omdb: " + str(data.get("Error") or "error")[:80]
            return None
        listed = data.get("Episodes")
        if not isinstance(listed, list):
            self.cache.last_error = "bad_omdb_payload"
            return None
        episodes: dict[str, EpisodeDetails] = {}
        unrated: list[int] = []
        for item in listed:
            if not isinstance(item, dict):
                continue
            try:
                number = int(str(item.get("Episode") or ""))
            except ValueError:
                continue
            if number <= 0:
                continue
            entry: EpisodeDetails = {}
            title = _clean_title(item.get("Title"))
            if title:
                entry["title"] = title
            rating = parse_float(str(item.get("imdbRating") or "").replace(",", "."), -1.0)
            if 0 < rating <= 10:
                votes = parse_int(str(item.get("imdbVotes") or "").replace(",", ""))
                entry.update({"rating": round(rating, 1), "votes": max(0, votes), "source": "IMDb"})
            else:
                unrated.append(number)
            if entry:
                episodes[str(number)] = entry
        return {"episodes": episodes, "unrated": unrated}

    def _fetch_episode_ratings(self, tmdb_id: int, season: int, epoch: int) -> dict[str, Any] | None:
        """Fetch season titles, fallback ratings and still paths from TMDB."""
        token = self.token()
        if not token:
            self.cache.last_error = "no_token"
            return None
        url = f"{TMDB_BASE}/tv/{int(tmdb_id)}/season/{int(season)}"

        def request(locale):
            return self._request_json(f"{url}?language={locale}", {"Authorization": "Bearer " + token},
                                      timeout=self.cache.timeout)

        try:
            data = request(self.cache.locale)
        except ProviderError as exc:
            if str(exc) == "HTTP 404":
                # Avoid repeated requests for seasons absent from TMDB.
                return {"updated": int(time.time()), "episodes": {}}
            self.cache.last_error = str(exc)
            return None
        if epoch != self.cache.epoch:
            return None
        if not isinstance(data, dict) or not isinstance(data.get("episodes"), list):
            self.cache.last_error = "bad_episode_payload"
            return None

        def numbered(rows):
            for item in rows:
                if isinstance(item, dict) and (number := parse_int(item.get("episode_number"))) > 0:
                    yield number, item

        def item_title(item):
            return _clean_title(item.get("name")) or _clean_title(item.get("original_name"))

        rows = list(numbered(data["episodes"]))
        titles = {n: item_title(item) for n, item in rows}
        missing = {n for n, item in rows if "name" in item and not _clean_title(item["name"]) and not titles[n]}
        if missing and self.cache.language == "ru":
            # Use English only for missing localized titles.
            english = None
            with suppress(ProviderError):
                english = request("en-US")
            if epoch != self.cache.epoch:
                return None
            if isinstance(english, dict) and isinstance(english.get("episodes"), list):
                for number, item in numbered(english["episodes"]):
                    if number in missing and not titles[number]:
                        titles[number] = item_title(item)

        episodes: dict[str, EpisodeDetails] = {}
        for number, item in rows:
            entry: EpisodeDetails = {"still_path": str(item.get("still_path") or "")}
            if titles[number]:
                entry["title"] = titles[number]
            rating = parse_float(item.get("vote_average"), -1.0)
            votes = max(0, parse_int(item.get("vote_count"), 0))
            if 0 < rating <= 10 and votes > 0:
                entry["rating"] = round(rating, 1)
                entry["votes"] = votes
            episodes[str(number)] = entry
        return {"updated": int(time.time()), "episodes": episodes}

    def _collect_stills(self, tmdb_id: int, season: int, episodes: dict[str, Any], epoch: int,
                        only: list[int] | None = None) -> dict[str, str]:
        """Cache missing episode stills at w300 resolution."""
        if tmdb_id <= 0 or not episodes:
            return {}
        wanted = {int(episode_number) for episode_number in (only or []) if int(episode_number) > 0}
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
        with suppress(OSError):
            self.cache.cache_dir.mkdir(parents=True, exist_ok=True)

        def fetch(job: tuple[str, str, str]) -> tuple[str, str] | None:
            number, still_path, filename = job
            target = self.cache.image_dir / filename
            if not target.is_file():
                if not self._download_image(f"{IMAGE_BASE}/w300{still_path}", filename, epoch):
                    return None
            return number, filename

        with ThreadPoolExecutor(max_workers=min(8, len(jobs))) as pool:
            return dict(row for row in pool.map(fetch, jobs) if row)

    def fetch(self, key: str, season: int, meta: SeasonRequest, epoch: int) -> SeasonResult | None:
        token_tmdb = self.token()
        omdb_key = self.omdb_key()
        tmdb_id = meta.tmdb_id
        if not omdb_key and not token_tmdb:
            self.cache.last_error = "no_token"
            return None
        imdb_id = self._resolve_imdb_id(key, tmdb_id, meta.title, token_tmdb, omdb_key) if omdb_key else ""
        if epoch != self.cache.epoch:
            return None
        omdb = self._fetch_omdb_ratings(imdb_id, season, omdb_key) if imdb_id else None
        if epoch != self.cache.epoch:
            return None

        use_tmdb = tmdb_id > 0 and bool(token_tmdb)
        tmdb = self._fetch_episode_ratings(tmdb_id, season, epoch) if use_tmdb else None
        if epoch != self.cache.epoch:
            return None
        local = list(meta.local_episodes)
        rows = (tmdb or {}).get("episodes") or {}
        stills = self._collect_stills(tmdb_id, season, rows, epoch, local)
        if epoch != self.cache.epoch:
            return None
        return merge_sources(omdb, rows, local, stills, imdb_id, tmdb is not None or not use_tmdb)

def merge_sources(omdb, rows, local, stills, imdb_id, checked) -> SeasonResult | None:
    """Prefer IMDb ratings and localized TMDB titles. Only fill requested gaps in IMDb data."""
    episodes: dict[str, EpisodeDetails] = {
        str(n): cast(EpisodeDetails, item.copy())
        for n, item in (omdb or {}).get("episodes", {}).items() if isinstance(item, dict)
    }
    needed = set(local or (omdb or {}).get("unrated", []))
    for key, item in rows.items():
        number = parse_int(key)
        if not isinstance(item, dict) or number <= 0:
            continue
        entry: EpisodeDetails = episodes.get(key, {})
        if title := _clean_title(item.get("title")):
            entry["title"] = title
        if (item.get("rating") and (omdb is None or number in needed)
                and not 0 < parse_float(entry.get("rating")) <= 10):
            entry.update({"rating": item["rating"], "votes": int(item.get("votes") or 0), "source": "TMDB"})
        if entry:
            episodes[key] = entry
    for key, filename in stills.items():
        episodes.setdefault(key, {})["still"] = filename
    if omdb is None and not episodes:
        return None
    return SeasonResult(updated=int(time.time()), episodes=episodes, source="omdb" if omdb is not None else "tmdb",
                        imdb_id=imdb_id, stills_checked=checked, titles_checked=checked)

class EpisodeQueue:
    def __init__(self, cache: MetadataCache, episodes: EpisodeCache, source: SeasonSource):
        self.cache = cache
        self.episodes = episodes
        self.source = source
        self._rating_queue: OrderedDict[tuple[str, int], SeasonRequest] = OrderedDict()
        self._rating_worker: threading.Thread | None = None
        self._rating_fetching: dict[tuple[str, int], tuple[int, ...]] = {}
        self._rating_failed: dict[tuple[str, int], float] = {}
        self._rating_pending: dict[str, PendingSeasons] = {}
        cache.on_invalidate(self.cancel)

    def cancel(self) -> None:
        self._rating_queue.clear()
        self._rating_pending.clear()
        self._rating_fetching.clear()
        self._rating_failed.clear()

    def busy(self) -> bool:
        with self.cache.lock:
            return bool(self._rating_queue or self._rating_fetching
                        or self._rating_worker and self._rating_worker.is_alive())

    @staticmethod
    def _season_list(seasons: Any) -> list[int]:
        if isinstance(seasons, (int, float, str)):
            seasons = [seasons]
        result: dict[int, None] = {}
        for value in seasons or []:
            with suppress(TypeError, ValueError):
                if not isinstance(value, bool) and (season := int(value)) >= 0:
                    result[season] = None
        return list(result)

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

    def request_episode_ratings(self, show: Mapping[str, Any], seasons: Any, *, priority: bool = False,
                                force: bool = False) -> bool:
        """Queue season ratings with TMDB as the fallback for IMDb data from OMDb."""
        if not isinstance(show, dict) or show.get("kind") == "movie" or show.get("tmdb_ref", "").startswith("movie:"):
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
        title = self.episodes.show_title_for_ratings(key, show)
        with self.cache.lock:
            # A manual match can supply an ID before the provider's season count arrives.
            if tmdb_id <= 0 or (key not in self.cache.data["shows"] and len(show.get("seasons") or []) > 1):
                pending = self._rating_pending.setdefault(key, PendingSeasons(title, show))
                pending.seasons.update(seasons_list)
                pending.title = pending.title or title
                pending.show = show
                if tmdb_id <= 0:
                    return False
            return self._queue_ratings_locked(key, tmdb_id, seasons_list, show, title, priority=priority, force=force)

    def _queue_ratings_locked(self, key: str, tmdb_id: int, seasons: list[int], show: Mapping[str, Any], title: str, *,
                              priority: bool = False, force: bool = False) -> bool:
        now = time.time()
        queued = False
        offsets = self.episodes.split_offsets_locked(key, show)
        if offsets:
            # Share one provider season, including still coverage, even when only one tab was opened.
            seasons = list(dict.fromkeys(1 if season in offsets else season for season in seasons))
            local_map = {1: list(range(1, len(show["episodes"]) + 1))}
        else:
            local_map = self._local_episode_map(show)
        for season in seasons:
            local = tuple(local_map.get(season, ()))
            if not force:
                if not self.episodes.rating_needs_refresh_locked(key, season, now, local):
                    continue
                if now - self._rating_failed.get((key, season), 0.0) < RATING_RETRY_AFTER_FAILURE:
                    continue
            token_key = (key, season)
            active = self._rating_fetching.get(token_key)
            if active is not None and set(local).issubset(active):
                continue
            self._rating_queue[token_key] = SeasonRequest(tmdb_id, local, title)
            if priority:
                self._rating_queue.move_to_end(token_key, last=False)
            queued = True
        if queued and (self._rating_worker is None or not self._rating_worker.is_alive()):
            self._rating_worker = threading.Thread(target=self._rating_worker_main, name="tmdb-ratings", daemon=True)
            self._rating_worker.start()
        return queued

    def activate(self, key: str, tmdb_id: Any) -> None:
        resolved = parse_int(tmdb_id, 0)
        if resolved <= 0:
            return
        with self.cache.lock:
            pending = self._rating_pending.pop(key, None)
            if pending and pending.seasons:
                title = pending.title or self.episodes.show_title_for_ratings(key)
                self._queue_ratings_locked(key, resolved, sorted(pending.seasons), pending.show, title)

    def _rating_worker_main(self) -> None:
        while True:
            with self.cache.lock:
                if not self._rating_queue:
                    self._rating_worker = None
                    return
                (key, season), meta = self._rating_queue.popitem(last=False)
                self._rating_fetching[key, season] = meta.local_episodes
                epoch = self.cache.epoch
            result = None
            try:
                result = self.source.fetch(key, season, meta, epoch)
            except Exception as exc:  # noqa: BLE001
                self.cache.last_error = type(exc).__name__
                result = None
            self._store_episode_ratings(key, season, meta, result, epoch)
            self.cache.flush(pending=bool(self._rating_queue))

    def _store_episode_ratings(self, key: str, season: int, meta: SeasonRequest, result: SeasonResult | None,
                               epoch: int) -> bool:
        with self.cache.disk_lock:
            with self.cache.lock:
                self._rating_fetching.pop((key, season), None)
                if self.cache.epoch != epoch:
                    return False
                if result is None:
                    self._rating_failed[(key, season)] = time.time()
                    if not self.cache.last_error:
                        self.cache.last_error = "ratings_failed"
                    return False
                ratings = _section(self.cache.data, "episode_ratings")
                show_ratings = _section(ratings, key)
                seasons = _section(show_ratings, "seasons")
                if meta.tmdb_id > 0:
                    show_ratings["tmdb_id"] = meta.tmdb_id
                if imdb_id := self.source.valid_imdb_id(result["imdb_id"]):
                    show_ratings["imdb_id"] = imdb_id
                season_entry = dict(result)
                season_entry["local_episodes"] = list(meta.local_episodes)
                del season_entry["imdb_id"]
                if result["source"] == "tmdb":
                    season_entry["retry_at"] = int(time.time() + RATING_RETRY_AFTER_FAILURE)
                seasons[str(int(season))] = season_entry
                self._rating_failed.pop((key, season), None)
                self.cache.publish_locked(key)
            return True

def _section(parent: dict[str, Any], key: str) -> dict[str, Any]:
    """Repair a malformed cache section without discarding its siblings."""
    if not isinstance(parent.get(key), dict):
        parent[key] = {}
    return parent[key]
