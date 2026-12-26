"""Fetch season data and merge source-specific results."""

from __future__ import annotations

import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, cast

from config import parse_float, parse_int
from metadata.cache import EpisodeCache, MetadataCache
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
            return self._request_json(
                f"{url}?language={locale}", {"Authorization": "Bearer " + token}, timeout=self.cache.timeout
            )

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
        missing = {
            n for n, item in rows if "name" in item and not _clean_title(item["name"]) and not titles[n]
        }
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
        for n, item in (omdb or {}).get("episodes", {}).items()
        if isinstance(item, dict)
    }
    needed = set(local or (omdb or {}).get("unrated", []))
    for key, item in rows.items():
        number = parse_int(key)
        if not isinstance(item, dict) or number <= 0:
            continue
        entry: EpisodeDetails = episodes.get(key, {})
        if title := _clean_title(item.get("title")):
            entry["title"] = title
        if (
            item.get("rating")
            and (omdb is None or number in needed)
            and not 0 < parse_float(entry.get("rating")) <= 10
        ):
            entry.update({"rating": item["rating"], "votes": int(item.get("votes") or 0), "source": "TMDB"})
        if entry:
            episodes[key] = entry
    for key, filename in stills.items():
        episodes.setdefault(key, {})["still"] = filename
    if omdb is None and not episodes:
        return None
    return SeasonResult(
        updated=int(time.time()),
        episodes=episodes,
        source="omdb" if omdb is not None else "tmdb",
        imdb_id=imdb_id,
        stills_checked=checked,
        titles_checked=checked,
    )
