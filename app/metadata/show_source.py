"""Resolve an identity, acquire its details and build a typed cache record."""

import time
from collections.abc import Callable, Mapping
from typing import Any

from config import parse_float, parse_int
from metadata.artwork import Artwork
from metadata.cache import MetadataCache
from metadata.models import ShowMetadata
from metadata.search import TitleLookup


class ShowSource:
    def __init__(self, cache: MetadataCache, lookup: TitleLookup, artwork: Artwork, token: Callable[[], str]):
        self.cache = cache
        self.lookup = lookup
        self.artwork = artwork
        self.token = token

    def _identify(self, show, token) -> tuple[int, str, str]:
        if show.get("tmdb_ref"):
            category, number = show["tmdb_ref"].split(":")
            tmdb_id = int(number)
            source = "selection"
        else:
            category = "movie" if show.get("kind") == "movie" else "tv"
            mapping = {} if category == "movie" else self.cache.mapping_for(show) or {}
            tmdb_id = parse_int(mapping.get("tmdb_id"), 0)
            source = "mapping" if tmdb_id > 0 else "search"
        if tmdb_id <= 0:
            with self.cache.lock:
                existing = self.cache.other_language_entry(self.cache.cache_key(show))
                tmdb_id = parse_int(existing.get("tmdb_id"), 0)

        if tmdb_id <= 0:
            tmdb_id = self.lookup.search_show(show.get("folder") or "", token, category) or 0
        return tmdb_id, category, source

    def fetch(self, show: Mapping[str, Any], epoch: int) -> ShowMetadata | None:
        token = self.token()
        if not token:
            self.cache.last_error = "no_token"
            return None
        tmdb_id, category, source = self._identify(show, token)
        if tmdb_id <= 0:
            self.cache.last_error = "no_match"
            return None
        details = self.lookup.fetch_details(tmdb_id, token, category)
        if details is None:
            self.cache.last_error = "details_failed"
            return None
        movie = category == "movie"
        images = self.artwork.for_show(tmdb_id, movie, details, epoch)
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
            "image_retry": images.retry,
            "poster_file": images.poster,
            "backdrop_file": images.backdrop,
            "updated": int(time.time()),
            "source": source,
        }
        return result
