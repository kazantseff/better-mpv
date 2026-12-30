"""Provider search and release details without any worker or queue state."""

import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import date
from typing import Any

from config import parse_float, parse_int
from metadata import _clean_title, _suggestion_queries, has_cyrillic, normalize_title, release_title, title_score
from metadata.cache import MetadataCache
from metadata.providers import TMDB_BASE, ProviderError

def _broadcast_order(days, groups=None):
    """Treat short midseason breaks as part of the same run, even across episode groups."""
    if not days or (not groups and len(days) != max(days)):
        return {}
    order = {}
    season, first = 1, 1
    previous = None
    for number in sorted(days):
        if previous is not None:
            gap = (days[number] - days[previous]).days
            if gap < 0:
                return {}
            # TV groups can split one season into several blocks of weekly broadcasts.
            if gap >= 183:
                if number == previous + 1:
                    first = number
                else:
                    # Use a verified group only to locate a boundary hidden by missing dates.
                    starts = [n for n in range(previous + 1, number + 1) if n in groups]
                    if len(starts) != 1:
                        return {}
                    first = starts[0]
                season += 1
        elif number != 1:
            return {}
        order[number] = season, number - first + 1
        previous = number
    return order

def _group_starts(groups, ids):
    """Only trust group boundaries if all regular episode IDs match in sequence."""
    starts = set()
    absolute = 0
    for group in sorted(groups, key=lambda group: group["order"]):
        episodes = group["episodes"]
        if all(item.get("season_number") == 0 for item in episodes):
            continue
        starts.add(absolute + 1)
        for item in episodes:
            absolute += 1
            if not ids.get(absolute) or item["id"] != ids[absolute]:
                return set()
    return starts if len(starts) > 1 and absolute == len(ids) else set()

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
            data = self.request(f"{TMDB_BASE}/search/{endpoint}?{params}", {"Authorization": "Bearer " + token},
                                timeout=min(4, self.cache.timeout))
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
                    ref, (weight,
                          dict(title=name, original=original, year=released, media=media, ref=ref, rating=parse_float(
                              candidate.get("vote_average"), 0), posterPath=candidate.get("poster_path") or "")))
            if candidates and max(score for score, _ in candidates.values()) >= 0.8:
                break
        return [item for _, item in sorted(candidates.values(), key=lambda pair: -pair[0])[:5]]

    def search_show(self, folder: str, token: str, category="tv") -> int | None:
        title, year = release_title(folder, episodic=category == "tv")
        normalized = normalize_title(title)
        if not normalized:
            return None
        candidates: set[int] = set()
        headers = {"Authorization": "Bearer " + token}
        date_field = "release_date" if category == "movie" else "first_air_date"
        attempts = [self.cache.locale, "ru-RU" if self.cache.language == "en" else "en-US"]
        for language in attempts:
            query = {"query": title, "language": language, "include_adult": "false"}
            if year:
                query["primary_release_year" if category == "movie" else "first_air_date_year"] = year
            params = urllib.parse.urlencode(query)
            try:
                data = self.request(f"{TMDB_BASE}/search/{category}?{params}", headers,
                                    timeout=self.cache.timeout)
            except ProviderError:
                continue
            results = data.get("results") if isinstance(data, dict) else None
            scores = {}
            for item in results or []:
                if not isinstance(item, dict):
                    continue
                tmdb_id = parse_int(item.get("id"), 0)
                if tmdb_id <= 0:
                    continue
                if year and item.get(date_field) and str(item[date_field])[:4] != year:
                    continue
                candidates.add(tmdb_id)
                names = [
                    str(item.get("name") or item.get("title") or ""),
                    str(item.get("original_name") or item.get("original_title") or "")
                ]
                scores[tmdb_id] = title_score(title, names)
            best = max(scores.values(), default=0)
            if best >= 0.55:
                winners = [key for key, score in scores.items() if score == best]
                return winners[0] if len(winners) == 1 else None

        return self._match_alternative(normalized, category, candidates, headers)

    def _match_alternative(self, normalized: str, category: str, candidates: set[int],
                           headers: dict[str, str]) -> int | None:
        """Verify aliases omitted from search results, with at most three extra requests."""
        if len(candidates) > 3:
            return None
        matches = []
        field = "titles" if category == "movie" else "results"
        for key in candidates:
            try:
                data = self.request(f"{TMDB_BASE}/{category}/{key}/alternative_titles", headers,
                                    timeout=self.cache.timeout)
            except ProviderError:
                return None
            if not isinstance(data, dict) or not isinstance(data.get(field), list):
                return None
            if any(isinstance(row, dict) and normalize_title(row.get("title")) == normalized
                   for row in data[field]):
                matches.append(key)
        return matches[0] if len(matches) == 1 else None

    def series_id(self, show):
        if show.get("kind") == "movie" or show.get("tmdb_ref", "").startswith("movie:"):
            return 0
        if show.get("tmdb_ref"):
            return int(show["tmdb_ref"].split(":")[1])
        cached = self.cache.cached(show)
        return parse_int(cached.get("tmdb_id"), 0) if cached else 0

    def _anime_order(self, series_id, token, ids, days):
        # Undated placeholders after the last scheduled episode do not affect its numbering.
        if not days or len(days) == max(days):
            return _broadcast_order(days)
        if not self.cache.downloads_enabled or not ids:
            return {}

        def get(path):
            return self.request(f"{TMDB_BASE}/tv/{path}", {"Authorization": "Bearer " + token},
                                timeout=self.cache.timeout)

        try:
            groups = get(f"{series_id}/episode_groups").get("results") or []
            # Prefer TV or original broadcast order. Never use arcs, DVD or absolute order.
            for kind in (7, 1):
                for group in groups:
                    if (group.get("type") == kind and group.get("group_count", 0) > 1
                            and re.fullmatch(r"[a-zA-Z0-9_-]+", group["id"]) and self.cache.downloads_enabled):
                        data = get("episode_group/" + group["id"])
                        return _broadcast_order(days, _group_starts(data["groups"], ids))
        except (ProviderError, KeyError, TypeError, ValueError, AttributeError):
            pass  # An optional order lookup must never discard the schedule.
        return {}

    def upcoming(self, series_id, today):
        """Use broadcast dates as supplied, without guessing time zones or weekly intervals."""
        token = self._token()
        if not self.cache.downloads_enabled or not token:
            raise ProviderError("no_token")
        show = self.fetch_details(series_id, token)
        if not show:
            raise ProviderError("details_failed")
        episodes = {}
        continuous = (show.get("number_of_seasons") == 1 and show.get("original_language") == "ja"
                      and any(g.get("id") == 16 for g in show.get("genres") or []))
        # A placeholder can have an episode number before it has a provider ID.
        ids: dict[int, int | None] = {}
        days: dict[int, date] = {}

        def add(episode):
            season = parse_int(episode.get("season_number"), 0)
            number = parse_int(episode.get("episode_number"), 0)
            if season <= 0 or number <= 0:
                return
            if continuous and season == 1:
                ids[number] = episode.get("id") or ids.get(number)
            try:
                day = date.fromisoformat(episode.get("air_date") or "")
            except (TypeError, ValueError):
                return
            if continuous and season == 1:
                days[number] = day
            if day >= today:
                episodes[season, number] = dict(day=day.isoformat(), label=f"S{season:02}E{number:02}")

        upcoming = show.get("next_episode_to_air") or {}
        add(upcoming)
        seasons = {parse_int(upcoming.get("season_number"), 0)}
        if show.get("status") not in ("Ended", "Canceled"):
            seasons.add(parse_int(show.get("number_of_seasons"), 0))
        seasons.update(
            parse_int(season_info.get("season_number"), 0) for season_info in show.get("seasons") or []
            if str(season_info.get("air_date") or "") >= today.isoformat())
        for season in sorted(seasons):
            if season <= 0 or not self.cache.downloads_enabled:
                continue
            url = f"{TMDB_BASE}/tv/{series_id}/season/{season}?language={self.cache.locale}"
            data = self.request(url, {"Authorization": "Bearer " + token}, timeout=self.cache.timeout)
            for episode in data.get("episodes") or []:
                add(episode)
        if continuous and episodes and all(season == 1 for season, _ in episodes):
            order = self._anime_order(series_id, token, ids, days)
            for (_, absolute), entry in episodes.items():
                if absolute in order:
                    season, number = order[absolute]
                    entry["label"] = f"S{season:02}E{number:02}"
        return [episodes[key] for key in sorted(episodes)]

    def fetch_details(self, tmdb_id: int, token: str, category="tv", *, report_errors=False) -> dict[str, Any] | None:
        failure = None
        headers = {"Authorization": "Bearer " + token}
        for language in ["en-US"] if self.cache.language == "en" else ["ru-RU", "en-US"]:
            try:
                data = self.request(f"{TMDB_BASE}/{category}/{tmdb_id}?language={language}", headers,
                                    timeout=self.cache.timeout)
            except ProviderError as exc:
                if report_errors and str(exc).startswith("HTTP 4"):
                    raise
                failure = exc
                continue
            if isinstance(data, dict) and data.get("id"):
                return data
        if report_errors and failure:
            raise failure
        return None
