"""Metadata records and the read-only interface used by views."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, TypedDict

from library.models import LibraryShow


class CachedMetadata(TypedDict, total=False):
    """Fields checked when reading local data, including incomplete legacy records."""

    title: str
    original_title: str
    overview: str
    tmdb_id: int | str | None
    year: int | str | None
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
    image_retry: bool
    poster_file: str | None
    backdrop_file: str | None
    updated: int
    source: str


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
    def cached(self, show: LibraryShow) -> CachedMetadata | None: ...
    def poster_file(self, show: LibraryShow) -> Path | None: ...
    def backdrop_file(self, show: LibraryShow) -> Path | None: ...
    def episode_title(self, show: LibraryShow, season: int | None, episode: int | None) -> str: ...
    def episode_rating(
        self, show: LibraryShow, season: int | None, episode: int | None
    ) -> EpisodeRating | None: ...
    def still_file(self, show: LibraryShow, season: int | None, episode: int | None) -> Path | None: ...
