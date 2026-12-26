"""Provider search and release details without any worker or queue state."""

from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import date
from typing import Any

from config import parse_float, parse_int
from metadata.cache import MetadataCache
from metadata.providers import (
    TMDB_BASE,
    ProviderError,
)
from metadata.titles import (
    _clean_title,
    _suggestion_queries,
    has_cyrillic,
    normalize_title,
    title_score,
)


class TitleLookup:
    def __init__(self, cache: MetadataCache, token: Callable[[], str], request: Callable[..., Any]):
        self.cache = cache
        self._token = token
        self.request = request

    def suggest_titles(self, kind, query, cancelled):
        """Return ranked candidates only. A partial title must never bind a library item."""
        title = normalize_title(query)
        if not self.cache.downloads_enabled or len(title) < 2:
            return []
        token = self._token()
        if not token:
            raise ProviderError("no_token")
        endpoint = {"movie": "movie", "series": "tv", "anime": "multi"}[kind]
        language = "ru-RU" if has_cyrillic(query) else "en-US"
        year = ""
        match = re.fullmatch(r"(.+) ((?:19|20)\d{2})", title)
        if match:
            title, year = match.groups()
        candidates: dict[str, tuple[float, dict[str, Any]]] = {}
        attempted: set[str] = set()
        for term in _suggestion_queries(title):
            if cancelled() or not self.cache.downloads_enabled or len(attempted) >= 4:
                break
            if term in attempted or len(term) < 2:
                continue
            attempted.add(term)
            params = urllib.parse.urlencode(dict(query=term, language=language, include_adult="false"))
            data = self.request(
                f"{TMDB_BASE}/search/{endpoint}?{params}",
                {"Authorization": "Bearer " + token},
                timeout=min(4, self.cache.timeout),
            )
            for candidate in data.get("results") or []:
                media = candidate.get("media_type", endpoint)
                if media not in ("movie", "tv") or candidate.get("adult"):
                    continue
                if kind == "anime" and 16 not in (candidate.get("genre_ids") or []):  # TMDB Animation
                    continue
                number = parse_int(candidate.get("id"), 0)
                name = _clean_title(candidate.get("title") or candidate.get("name"))
                original = _clean_title(candidate.get("original_title") or candidate.get("original_name"))
                if number <= 0 or not name:
                    continue
                released = str(candidate.get("release_date") or candidate.get("first_air_date") or "")[:4]
                if not released.isdecimal():
                    released = ""
                score = title_score(title, [name, original])
                if term != title and score < 0.58:
                    continue
                ref = f"{media}:{number}"
                weight = score + (0.25 if year and year == released else 0)
                candidates.setdefault(
                    ref,
                    (
                        weight,
                        dict(
                            title=name,
                            original=original,
                            year=released,
                            media=media,
                            ref=ref,
                            rating=parse_float(candidate.get("vote_average"), 0),
                            posterPath=candidate.get("poster_path") or "",
                        ),
                    ),
                )
            if candidates and max(score for score, _ in candidates.values()) >= 0.8:
                break
        return [item for _, item in sorted(candidates.values(), key=lambda pair: -pair[0])[:5]]

    def search_show(self, folder: str, token: str, category="tv") -> int | None:
        year = ""
        if category == "movie":
            title = folder.replace(".", " ").replace("_", " ")
            match = re.search(r"(?<!\d)(?:19|20)\d{2}(?!\d)", title)
            if match and title[: match.start()].strip(" (["):
                year = match.group()
                title = title[: match.start()].strip(" ([")
            folder = (
                re.split(r"\b(?:2160p|1080p|720p|4k|bluray|web-dl)\b", title, flags=re.I)[0].strip(" -[(")
                or folder
            )
        attempts = [self.cache.locale, "ru-RU" if self.cache.language == "en" else "en-US"]
        for language in attempts:
            params = urllib.parse.urlencode({"query": folder, "language": language, "include_adult": "false"})
            if year:
                params += "&primary_release_year=" + year
            try:
                data = self.request(
                    f"{TMDB_BASE}/search/{category}?{params}",
                    {"Authorization": "Bearer " + token},
                    timeout=self.cache.timeout,
                )
            except ProviderError:
                continue
            results = data.get("results") if isinstance(data, dict) else None
            best: tuple[float, int] | None = None
            for item in results or []:
                if not isinstance(item, dict):
                    continue
                tmdb_id = parse_int(item.get("id"), 0)
                if tmdb_id <= 0:
                    continue
                names = [
                    str(item.get("name") or item.get("title") or ""),
                    str(item.get("original_name") or item.get("original_title") or ""),
                ]
                score = title_score(folder, names)
                if best is None or score > best[0]:
                    best = (score, tmdb_id)
            if best and best[0] >= 0.55:
                return best[1]
        return None

    def series_id(self, show):
        if show.get("kind") == "movie" or show.get("tmdb_ref", "").startswith("movie:"):
            return 0
        if show.get("tmdb_ref"):
            return int(show["tmdb_ref"].split(":")[1])
        cached = self.cache.cached(show)
        return parse_int(cached.get("tmdb_id"), 0) if cached else 0

    def upcoming(self, series_id, today):
        """Use broadcast dates as supplied, without guessing time zones or weekly intervals."""
        token = self._token()
        if not self.cache.downloads_enabled or not token:
            raise ProviderError("no_token")
        show = self.fetch_details(series_id, token)
        if not show:
            raise ProviderError("details_failed")
        episodes = {}

        def add(episode):
            try:
                day = date.fromisoformat(episode.get("air_date") or "")
            except (TypeError, ValueError):
                return
            season = parse_int(episode.get("season_number"), 0)
            number = parse_int(episode.get("episode_number"), 0)
            if day >= today and season > 0 and number > 0:
                episodes[season, number] = dict(day=day.isoformat(), label=f"S{season:02}E{number:02}")

        upcoming = show.get("next_episode_to_air") or {}
        add(upcoming)
        seasons = {parse_int(upcoming.get("season_number"), 0)}
        if show.get("status") not in ("Ended", "Canceled"):
            seasons.add(parse_int(show.get("number_of_seasons"), 0))
        seasons.update(
            parse_int(season_info.get("season_number"), 0)
            for season_info in show.get("seasons") or []
            if str(season_info.get("air_date") or "") >= today.isoformat()
        )
        for season in sorted(seasons):
            if season <= 0 or not self.cache.downloads_enabled:
                continue
            url = f"{TMDB_BASE}/tv/{series_id}/season/{season}?language={self.cache.locale}"
            data = self.request(url, {"Authorization": "Bearer " + token}, timeout=self.cache.timeout)
            for episode in data.get("episodes") or []:
                add(episode)
        return [episodes[key] for key in sorted(episodes)]

    def fetch_details(self, tmdb_id: int, token: str, category="tv") -> dict[str, Any] | None:
        headers = {"Authorization": "Bearer " + token}
        for language in ["en-US"] if self.cache.language == "en" else ["ru-RU", "en-US"]:
            try:
                data = self.request(
                    f"{TMDB_BASE}/{category}/{tmdb_id}?language={language}",
                    headers,
                    timeout=self.cache.timeout,
                )
            except ProviderError:
                continue
            if isinstance(data, dict) and data.get("id"):
                return data
        return None
