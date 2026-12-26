"""Domain shapes shared by scanning, progress and catalog assembly."""

from typing import NotRequired, TypedDict


class PlaybackProgress(TypedDict):
    position: float
    duration: float
    updated: float
    finished: bool
    percent: NotRequired[float]


class Episode(TypedDict):
    id: str
    path: str
    filename: str
    label: str
    season: int
    episode: int
    bytes: int | None
    created: float | None
    added: NotRequired[float]
    missing: NotRequired[bool]
    play_count: NotRequired[int]
    progress: NotRequired[PlaybackProgress | None]


class Season(TypedDict):
    season: int
    label: str
    episode_count: int
    watched_count: int
    started_count: int


class ScannedShow(TypedDict):
    id: str
    folder: str
    show_dir: str
    root: str
    kind: str
    episode_count: int
    seasons: list[Season]
    episodes: list[Episode]
    added: NotRequired[float]
    missing: NotRequired[bool]
