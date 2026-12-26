from typing import TypedDict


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
