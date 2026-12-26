"""Fetch season data and merge source-specific results."""

from __future__ import annotations

import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, cast

from config import parse_float, parse_int
from metadata.cache import MetadataCache
from metadata.episode_cache import EpisodeCache
from metadata.models import EpisodeDetails, SeasonRequest, SeasonResult
from metadata.providers import (
    IMAGE_BASE,
    OMDB_BASE,
    TMDB_BASE,
    ProviderError,
)
from metadata.titles import (
    _clean_title,
)


class SeasonSource:
    def __init__(
        self,
        cache: MetadataCache,
        episodes: EpisodeCache,
        token: Callable[[], str],
        omdb_key: Callable[[], str],
        request: Callable[..., Any],
        download: Callable[[str, str, int], bool],
    ):
        self.cache = cache
        self.episodes = episodes
        self.token = token
        self.omdb_key = omdb_key
        self._request_json = request
        self._download_image = download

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
                data = self._request_json(
                    f"{TMDB_BASE}/tv/{int(tmdb_id)}/external_ids",
                    {"Authorization": "Bearer " + token_tmdb},
                    timeout=self.cache.timeout,
                )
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
                number = int(str(item.get("Episode") or "").strip())
            except (TypeError, ValueError):
                continue
            if number <= 0:
                continue
            entry: EpisodeDetails = {}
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
        """Fetch season titles, fallback ratings and still paths from TMDB."""
        token = self.token()
        if not token:
            self.cache.last_error = "no_token"
            return None
        params = urllib.parse.urlencode({"language": self.cache.locale})
        url = f"{TMDB_BASE}/tv/{int(tmdb_id)}/season/{int(season)}?{params}"
        try:
            data = self._request_json(url, {"Authorization": "Bearer " + token}, timeout=self.cache.timeout)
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
        if missing and self.cache.language == "ru":
            # Fill missing localized titles from the English response.
            en_params = urllib.parse.urlencode({"language": "en-US"})
            try:
                en_data = self._request_json(
                    f"{TMDB_BASE}/tv/{int(tmdb_id)}/season/{int(season)}?{en_params}",
                    {"Authorization": "Bearer " + token},
                    timeout=self.cache.timeout,
                )
            except ProviderError:
                en_data = None
            if epoch != self.cache.epoch:
                return None
            if isinstance(en_data, dict) and isinstance(en_data.get("episodes"), list):
                for item in en_data["episodes"]:
                    if not isinstance(item, dict):
                        continue
                    number = parse_int(item.get("episode_number"), 0)
                    if number in missing and not titles.get(number):
                        titles[number] = item_title(item)

        episodes: dict[str, EpisodeDetails] = {}
        for item in raw_episodes:
            number = parse_int(item.get("episode_number"), 0)
            if number <= 0:
                continue
            entry: EpisodeDetails = {"still_path": str(item.get("still_path") or "")}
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
        try:
            self.cache.cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

        def fetch(job: tuple[str, str, str]) -> tuple[str, str] | None:
            number, still_path, filename = job
            target = self.cache.image_dir / filename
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

    def fetch(
        self,
        key: str,
        season: int,
        meta: SeasonRequest,
        epoch: int,
    ) -> SeasonResult | None:
        token_tmdb = self.token()
        omdb_key = self.omdb_key()
        tmdb_id = meta.tmdb_id
        title = meta.title
        local_episodes = list(meta.local_episodes)
        imdb_id = ""
        omdb_result = None
        if omdb_key:
            imdb_id = self._resolve_imdb_id(key, tmdb_id, title, token_tmdb, omdb_key)
            if imdb_id:
                omdb_result = self._fetch_omdb_ratings(imdb_id, season, omdb_key)
        if epoch != self.cache.epoch:
            return None
        tmdb_loaded = False
        tmdb_eps: dict[str, Any] = {}
        if tmdb_id > 0 and token_tmdb:
            tmdb_data = self._fetch_episode_ratings(tmdb_id, season, epoch)
            if epoch != self.cache.epoch:
                return None
            if isinstance(tmdb_data, dict):
                tmdb_loaded = True
                tmdb_eps = tmdb_data.get("episodes") or {}
        stills = self._collect_stills(tmdb_id, season, tmdb_eps, epoch, local_episodes) if tmdb_loaded else {}
        if epoch != self.cache.epoch:
            return None
        stills_checked = bool(tmdb_loaded or not token_tmdb or tmdb_id <= 0)
        titles_checked = bool(tmdb_loaded or not token_tmdb or tmdb_id <= 0)
        if not omdb_key and not token_tmdb:
            self.cache.last_error = "no_token"
        return merge_sources(
            omdb_result,
            tmdb_eps,
            local_episodes,
            stills,
            imdb_id,
            tmdb_loaded,
            stills_checked,
            titles_checked,
        )


def merge_sources(
    omdb_result, tmdb_eps, local_episodes, stills, imdb_id, tmdb_loaded, stills_checked, titles_checked
) -> SeasonResult | None:
    """Prefer IMDb ratings and localized TMDB titles, and fill gaps from TMDB."""
    if omdb_result is not None:
        episodes: dict[str, EpisodeDetails] = {}
        for raw_number, raw_item in (omdb_result.get("episodes") or {}).items():
            if isinstance(raw_item, dict):
                episodes[str(raw_number)] = cast(EpisodeDetails, dict(raw_item))
        # Find local episodes missing IMDb ratings. Without local episode
        # numbers, use the entries marked N/A by OMDb.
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
        for episode_key, filename in stills.items():
            episodes.setdefault(episode_key, {})["still"] = filename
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
        for episode_key, item in tmdb_eps.items():
            if not isinstance(item, dict):
                continue
            fallback: EpisodeDetails = {}
            title = _clean_title(item.get("title"))
            if title:
                fallback["title"] = title
            if item.get("rating"):
                fallback.update(
                    {"rating": item["rating"], "votes": int(item.get("votes") or 0), "source": "TMDB"}
                )
            if episode_key in stills:
                fallback["still"] = stills[episode_key]
            if fallback:
                episodes[str(episode_key)] = fallback
        if episodes:
            return {
                "updated": int(time.time()),
                "episodes": episodes,
                "source": "tmdb",
                "imdb_id": imdb_id,
                "stills_checked": True,
                "titles_checked": True,
            }
    return None
