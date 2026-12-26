"""Coordinate title lookup, artwork downloads and background metadata refreshes."""

from __future__ import annotations

import os
import re
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

from config import parse_float, parse_int
from metadata.episodes import EpisodeMetadata
from metadata.models import ShowMetadata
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
)
from metadata.titles import (
    _clean_title,
    _suggestion_queries,
    has_cyrillic,
    normalize_title,
    title_score,
)

__all__ = [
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


class MetadataService(EpisodeMetadata):
    @staticmethod
    def _request_json(url: str, headers: dict[str, str] | None = None, timeout: float = 8.0) -> Any:
        return http_json(url, headers, timeout=timeout) if headers else http_json(url, timeout=timeout)

    def prefetch(self, shows: list[dict[str, Any]], *, expected_epoch: int | None = None) -> bool:
        # Read the token once per pass even if many folders are queued.
        if not self._downloads or not shows or not self._token():
            return False
        now = time.time()
        with self._lock:
            epoch = self._epoch
            if expected_epoch is not None and expected_epoch != epoch:
                return False
            pending = {
                key: show
                for show in shows
                if (key := self.cache_key(show))
                and (epoch, key) not in self._fetching
                and not self._recently_failed(key, now)
            }
            entries = self._meta["shows"].copy()
        needed = {
            key: show
            for key, show in pending.items()
            if self._entry_needs_refresh(key, entries.get(key), now)
        }
        with self._lock:
            if epoch != self._epoch:
                return False
            if not self._downloads:
                return False
            self._queued.update(needed)
            if self._worker is not None:
                return True
            if not self._queued:
                return False
            self._worker = threading.Thread(target=self._prefetch_worker, daemon=True, name="tmdb-prefetch")
            self._worker.start()
            return True

    def _prefetch_worker(self) -> None:
        while True:
            with self._lock:
                if not self._queued:
                    self._worker = None
                    return
                key = next(iter(self._queued))
                show = self._queued.pop(key)
                epoch = self._epoch
            try:
                self.ensure_show(show, epoch=epoch)
            except Exception as exc:
                self.last_error = type(exc).__name__

    def suggest_titles(self, kind, query, cancelled):
        """Return ranked candidates only. A partial title must never bind a library item."""
        title = normalize_title(query)
        if not self._downloads or len(title) < 2:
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
            if cancelled() or not self._downloads or len(attempted) >= 4:
                break
            if term in attempted or len(term) < 2:
                continue
            attempted.add(term)
            params = urllib.parse.urlencode(dict(query=term, language=language, include_adult="false"))
            data = http_json(
                f"{TMDB_BASE}/search/{endpoint}?{params}",
                {"Authorization": "Bearer " + token},
                timeout=min(4, self.timeout),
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
            if candidates and max(s for s, _ in candidates.values()) >= 0.8:
                break
        return [item for _, item in sorted(candidates.values(), key=lambda pair: -pair[0])[:5]]

    def _search_show(self, folder: str, token: str, category="tv") -> int | None:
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
        attempts = [self.locale, "ru-RU" if self.language == "en" else "en-US"]
        for language in attempts:
            params = urllib.parse.urlencode({"query": folder, "language": language, "include_adult": "false"})
            if year:
                params += "&primary_release_year=" + year
            try:
                data = http_json(
                    f"{TMDB_BASE}/search/{category}?{params}",
                    {"Authorization": "Bearer " + token},
                    timeout=self.timeout,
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
        return parse_int((self.cached(show) or {}).get("tmdb_id"), 0)

    def upcoming(self, series_id, today):
        """Use broadcast dates as supplied, without guessing time zones or weekly intervals."""
        token = self._token()
        if not self._downloads or not token:
            raise ProviderError("no_token")
        show = self._fetch_details(series_id, token)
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
            parse_int(s.get("season_number"), 0)
            for s in show.get("seasons") or []
            if str(s.get("air_date") or "") >= today.isoformat()
        )
        for season in sorted(seasons):
            if season <= 0 or not self._downloads:
                continue
            url = f"{TMDB_BASE}/tv/{series_id}/season/{season}?language={self.locale}"
            data = http_json(url, {"Authorization": "Bearer " + token}, timeout=self.timeout)
            for episode in data.get("episodes") or []:
                add(episode)
        return [episodes[key] for key in sorted(episodes)]

    def _fetch_details(self, tmdb_id: int, token: str, category="tv") -> dict[str, Any] | None:
        headers = {"Authorization": "Bearer " + token}
        for language in ["en-US"] if self.language == "en" else ["ru-RU", "en-US"]:
            try:
                data = http_json(
                    f"{TMDB_BASE}/{category}/{tmdb_id}?language={language}", headers, timeout=self.timeout
                )
            except ProviderError:
                continue
            if isinstance(data, dict) and data.get("id"):
                return data
        return None

    def _download_image(self, url: str, filename: str, epoch: int) -> bool:
        # Stage downloads separately so clearing the cache can invalidate
        # in-flight images immediately without waiting for the network.
        with tempfile.TemporaryDirectory(dir=self.cache_dir) as tmp:
            image = Path(tmp) / filename
            if not _download_file(url, image):
                return False
            with self._disk_lock:
                if epoch != self._epoch:
                    return False
                self.image_dir.mkdir(parents=True, exist_ok=True)
                os.replace(image, self.image_dir / filename)
                return True

    def pick_poster(self, url, ref, epoch, online):
        """Share local library posters and cache provider images for the recommendation UI."""
        if re.fullmatch(r"(?:movie|tv):[1-9]\d*", ref):
            category, number = ref.split(":")
            media_id = "movie_" + number if category == "movie" else number
            for prefix in ("en_", "") if self.language == "en" else ("", "en_"):
                local = self.image_dir / f"poster_{prefix}{media_id}.jpg"
                if local.is_file():
                    return local.resolve().as_uri()
        match = re.fullmatch(re.escape(IMAGE_BASE) + r"/w342/([\w-]+\.(?:jpg|jpeg|png|webp))", url)
        if not match:
            return ""
        filename = "pick_" + match[1]
        local = self.image_dir / filename
        if not local.is_file() and online and self._downloads and epoch == self.cache_epoch:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            self._download_image(url, filename, epoch)
        return local.resolve().as_uri() if local.is_file() else ""

    def _fetch_metadata(self, show: dict[str, Any], epoch: int) -> ShowMetadata | None:
        token = self._token()
        if not token:
            self.last_error = "no_token"
            return None

        if show.get("tmdb_ref"):
            category, number = show["tmdb_ref"].split(":")
            tmdb_id = int(number)
            source = "selection"
        else:
            category = "movie" if show.get("kind") == "movie" else "tv"
            mapping = {} if category == "movie" else self._mapping_for(show) or {}
            tmdb_id = parse_int(mapping.get("tmdb_id"), 0)
            source = "mapping" if tmdb_id > 0 else "search"
        movie = category == "movie"
        if tmdb_id <= 0:
            with self._lock:
                existing = self._other_language_entry(self.cache_key(show))
                tmdb_id = parse_int(existing.get("tmdb_id"), 0)

        if tmdb_id <= 0:
            tmdb_id = self._search_show(show.get("folder") or "", token, category) or 0
        if tmdb_id <= 0:
            self.last_error = "no_match"
            return None

        details = self._fetch_details(tmdb_id, token, category)
        if details is None:
            self.last_error = "details_failed"
            return None

        self.image_dir.mkdir(parents=True, exist_ok=True)
        media_id = f"movie_{tmdb_id}" if movie else str(tmdb_id)
        if self.language == "en":
            media_id = "en_" + media_id
        poster_file = f"poster_{media_id}.jpg"
        backdrop_file = f"backdrop_{media_id}.jpg"
        poster_path = str(details.get("poster_path") or "")
        backdrop_path = str(details.get("backdrop_path") or "")
        poster_ok = (self.image_dir / poster_file).is_file()
        if not poster_ok and poster_path:
            poster_ok = self._download_image(f"{IMAGE_BASE}/w500{poster_path}", poster_file, epoch)
        backdrop_ok = (self.image_dir / backdrop_file).is_file()
        if not backdrop_ok and backdrop_path:
            backdrop_ok = self._download_image(f"{IMAGE_BASE}/w1280{backdrop_path}", backdrop_file, epoch)

        if movie:
            details = dict(
                details,
                name=details.get("title"),
                original_name=details.get("original_title"),
                first_air_date=details.get("release_date"),
            )
        first_air = str(details.get("first_air_date") or "")
        year = parse_int(first_air[:4], 0) if len(first_air) >= 4 else 0
        genres = []
        for genre in details.get("genres") or []:
            if isinstance(genre, dict) and genre.get("name"):
                genres.append(str(genre["name"]))

        result: ShowMetadata = {
            "tmdb_id": tmdb_id,
            "title": str(details.get("name") or details.get("original_name") or show.get("folder") or ""),
            "original_title": str(details.get("original_name") or ""),
            "overview": str(details.get("overview") or ""),
            "year": year or None,
            "genres": genres[:4],
            "rating": round(parse_float(details.get("vote_average"), 0.0), 1) or None,
            "seasons": parse_int(details.get("number_of_seasons"), 0) or None,
            "episodes": parse_int(details.get("number_of_episodes"), 0) or None,
            "status": str(details.get("status") or ""),
            "image_retry": bool((poster_path and not poster_ok) or (backdrop_path and not backdrop_ok)),
            "poster_file": poster_file if poster_ok else None,
            "backdrop_file": backdrop_file if backdrop_ok else None,
            "updated": int(time.time()),
            "source": source,
        }
        return result

    def ensure_show(
        self, show: dict[str, Any], force: bool = False, *, epoch: int | None = None
    ) -> dict[str, Any] | None:
        key = self.cache_key(show)
        if not key:
            return None
        now = time.time()
        with self._lock:
            if epoch is not None and epoch != self._epoch:
                return None
            epoch = self._epoch
            existing = self._meta["shows"].get(key)
            existing_copy = dict(existing) if isinstance(existing, dict) else None
            if not force and isinstance(existing, dict) and not self._entry_needs_refresh(key, existing, now):
                return existing_copy
            if (epoch, key) in self._fetching:
                return existing_copy
            self._fetching.add((epoch, key))

        try:
            result = self._fetch_metadata(show, epoch)
        except Exception as exc:  # noqa: BLE001
            self.last_error = type(exc).__name__
            result = None

        with self._disk_lock:
            with self._lock:
                self._fetching.discard((epoch, key))
                if self._epoch != epoch:
                    return None
                if result is None:
                    self._failed[key] = time.time()
                    return existing_copy
                self._meta["shows"][key] = result
                if result.get("image_retry"):
                    self._failed[key] = time.time()
                else:
                    self._failed.pop(key, None)
                self.last_error = None
                self.generation += 1
                self._revisions[key] = self.generation
                snapshot = {
                    "version": 1,
                    "shows": self._meta["shows"].copy(),
                    "episode_ratings": self._meta.get("episode_ratings", {}).copy(),
                }
            self._save_meta(snapshot)
        self._activate_pending_ratings(key, result.get("tmdb_id"))
        return dict(result)
