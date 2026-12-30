"""Shared metadata records and title matching."""

import difflib
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Protocol, TypedDict

from library import LibraryShow

class EpisodeRelease(TypedDict):
    season_number: int
    episode_number: int
    air_date: str

def episode_release(value: Any) -> EpisodeRelease | None:
    """Keep regular episode coordinates and an optional date, never titles or plot details."""
    if not isinstance(value, dict):
        return None
    season, episode = value.get("season_number"), value.get("episode_number")
    if type(season) is not int or type(episode) is not int or min(season, episode) <= 0:
        return None
    try:
        day = date.fromisoformat(value.get("air_date") or "").isoformat()
    except (TypeError, ValueError):
        day = ""
    return EpisodeRelease(season_number=season, episode_number=episode, air_date=day)

class CachedMetadata(TypedDict, total=False):
    """Fields checked when reading local data, including incomplete legacy records."""

    title: str
    original_title: str
    overview: str
    tmdb_id: int | str | None
    year: int | str | None
    episodes: int | None
    ongoing: bool
    next_episode_to_air: EpisodeRelease | None
    last_episode_to_air: EpisodeRelease | None
    genres: list[str]
    rating: float | None
    poster_file: str | None
    backdrop_file: str | None

class ShowMetadata(TypedDict):
    tmdb_id: int
    title: str
    original_title: str
    overview: str
    year: int | None
    genres: list[str]
    rating: float | None
    seasons: int | None
    episodes: int | None
    status: str
    ongoing: bool
    next_episode_to_air: EpisodeRelease | None
    last_episode_to_air: EpisodeRelease | None
    artwork_version: int
    image_retry: bool
    poster_file: str | None
    backdrop_file: str | None
    updated: int
    source: str

def ongoing_series(status: Any) -> bool:
    return status in ("Returning Series", "In Production", "Planned", "Pilot")

class EpisodeRating(TypedDict):
    rating: float
    votes: int
    source: str

@dataclass(frozen=True)
class SeasonRequest:
    tmdb_id: int
    local_episodes: tuple[int, ...]
    title: str

@dataclass
class PendingSeasons:
    title: str
    seasons: set[int] = field(default_factory=set)
    episodes: dict[int, list[int]] = field(default_factory=dict)

class EpisodeDetails(TypedDict, total=False):
    title: str
    votes: int
    rating: float
    source: str
    still: str
    still_path: str

class SeasonResult(TypedDict):
    updated: int
    episodes: dict[str, EpisodeDetails]
    source: str
    imdb_id: str
    stills_checked: bool
    titles_checked: bool

class MetadataReader(Protocol):
    def cached(self, show: LibraryShow) -> CachedMetadata | None:
        ...

    def poster_file(self, show: LibraryShow) -> Path | None:
        ...

    def backdrop_file(self, show: LibraryShow) -> Path | None:
        ...

    def episode_title(self, show: LibraryShow, season: int | None, episode: int | None) -> str:
        ...

    def episode_rating(self, show: LibraryShow, season: int | None, episode: int | None) -> EpisodeRating | None:
        ...

    def still_file(self, show: LibraryShow, season: int | None, episode: int | None) -> Path | None:
        ...

def normalize_title(value: Any) -> str:
    text = str(value or "").lower().replace("ё", "е")
    text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE)
    return " ".join(text.split())

_RELEASE_TAG = re.compile(
    r"\b(?:(?:480|576|720|1080|1440|2160|4320)[pi]|4k|web[ -]?(?:dl|rip)|blu[ -]?ray|"
    r"(?:bd|dvd)rip|hdtv|remux|[xh] ?26[45]|hevc)\b", re.I)
_SEASON_SUFFIX = re.compile(r"[\s\[(-]+(?:s|season *|сезон *)\d{1,2}[\]) ]*$", re.I)
_YEAR_SUFFIX = re.compile(r"[\s\[(]+((?:18|19|20|21)\d{2})[\]) ]*$")

def release_title(folder: str, *, episodic: bool) -> tuple[str, str]:
    """Extract the search title and release year without changing the library identity."""
    title = " ".join(folder.replace(".", " ").replace("_", " ").split())
    tag = _RELEASE_TAG.search(title)
    if tag and (prefix := title[:tag.start()].rstrip(" -[(")):
        # Only interpret a leading bracketed label as a release group alongside a technical tag.
        title = re.sub(r"^\[[^]]+\] *", "", prefix) or prefix
    if episodic:
        title = _SEASON_SUFFIX.sub("", title) or title
    year = ""
    match = _YEAR_SUFFIX.search(title)
    if match and match.start():
        title, year = title[:match.start()], match[1]
    return title or folder, year

def _clean_title(value: Any) -> str:
    """Treat empty episode titles and N/A as missing."""
    if not isinstance(value, str):
        return ""
    text = " ".join(value.replace("\x00", " ").split())
    if not text or text.upper() in ("N/A", "NONE", "NULL"):
        return ""
    return text[:200]

def has_cyrillic(text: Any) -> bool:
    return any("\u0400" <= ch <= "\u04ff" for ch in str(text or ""))

def title_score(query: str, names: list[str]) -> float:
    normalized_query = normalize_title(query)
    if not normalized_query:
        return 0.0
    best = 0.0
    query_tokens = set(normalized_query.split())
    for raw in names:
        normalized_title = normalize_title(raw)
        if not normalized_title:
            continue
        if normalized_query == normalized_title:
            return 1.0
        if normalized_title.startswith(normalized_query) or normalized_query.startswith(normalized_title):
            score = 0.85 + 0.1 * min(len(normalized_query), len(normalized_title)) / max(
                len(normalized_query), len(normalized_title))
        else:
            ratio = difflib.SequenceMatcher(None, normalized_query, normalized_title).ratio()
            title_tokens = set(normalized_title.split())
            union = query_tokens | title_tokens
            jaccard = len(query_tokens & title_tokens) / len(query_tokens | title_tokens) if union else 0.0
            score = max(ratio, 0.6 * ratio + 0.4 * jaccard)
        if score > best:
            best = score
    return best

def _suggestion_queries(title):
    """Broaden a failed TMDB query, then rank the results against the original input."""
    yield title
    if len(title) < 4:
        return
    # Accidental key repeats. Try one change at a time to preserve valid double letters.
    for match in re.finditer(r"([^\W\d_])\1+", title):
        yield title[:match.start()] + title[match.start() + 1:]
    words = title.split()
    if len(words) > 1:
        yield " ".join(words[:-1])
        yield " ".join(words[1:])
        yield max(words, key=len)
    else:
        yield title[:max(2, len(title) * 2 // 3)]
        yield title[:max(2, len(title) // 2)]
