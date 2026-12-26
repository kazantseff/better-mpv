"""Domain shapes shared by scanning, progress and catalog assembly."""

from typing import NamedTuple, NotRequired, TypedDict


class PlaybackProgress(TypedDict):
    position: float
    duration: float
    updated: float
    finished: bool
    percent: NotRequired[float]
    path: NotRequired[str]
    original_path: NotRequired[str]
    relocated: NotRequired[bool]


class ResumeEntry(TypedDict):
    path: str
    position: float
    duration: float
    updated: float
    finished: bool | None


class ResumeFile(TypedDict):
    entries: list[ResumeEntry]
    source: str
    legacy_used: bool
    state_file: str | None
    legacy_file: str | None


class IndexedPath(TypedDict):
    path: str
    show_id: str
    missing: NotRequired[bool]


class PathIndex(NamedTuple):
    by_path: dict[str, IndexedPath]
    by_filename: dict[str, list[IndexedPath]]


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
    watch_count: NotRequired[int]
    progress: NotRequired[PlaybackProgress | None]


class Season(TypedDict):
    season: int
    label: str
    episode_count: int
    completed_episode_count: int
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


class ProgressSummary(TypedDict):
    active_path: str
    active_missing: bool
    active_episode_id: str
    active_label: str
    active_season: int
    position: float
    duration: float
    percent: float
    finished: bool
    updated: float
    next_path: str | None
    next_label: str | None
    resume_path: str
    resume_position: float
    resume_kind: str
    remaining: float
    finished_count: int


class LibraryShow(TypedDict):
    id: str
    folder: str
    kind: str
    added: float
    updated: float
    show_dir: NotRequired[str]
    root: NotRequired[str]
    seasons: list[Season]
    episodes: list[Episode]
    episode_count: int
    available_count: int
    watch_count: int
    completed_episode_count: NotRequired[int]
    started_count: NotRequired[int]
    is_watched: NotRequired[bool]
    fileless: NotRequired[bool]
    missing: NotRequired[bool]
    personal_rating: NotRequired[int]
    tmdb_ref: NotRequired[str]
    can_continue: bool
    has_progress: bool
    progress: ProgressSummary | None


class LibraryRoot(TypedDict):
    path: str
    kind: str
    exists: bool
    show_count: int
    episode_count: int


class ScanResult(TypedDict):
    shows: list[ScannedShow]
    roots: list[LibraryRoot]
    episode_count: int


class ProgressReport(TypedDict):
    source: str
    legacy_used: bool
    unresolved: int
    state_file: str | None
    relocated_count: int


class CatalogSnapshot(TypedDict):
    shows: list[LibraryShow]
    roots: list[LibraryRoot]
    episode_count: int
    show_count: int
    progress: ProgressReport
    scanned_at: int
    catalog_revision: int


class EpisodeMatch(TypedDict):
    show: LibraryShow
    episode: Episode


class CachedShow(NamedTuple):
    progress: dict[str, PlaybackProgress]
    threshold: float
    counts: dict[str, int]
    show: LibraryShow
