"""Fields published to QML. Only this boundary uses Qt property spelling."""

from typing import NotRequired, TypedDict


class RatingFields(TypedDict):
    hasRating: bool
    rating: float
    ratingText: str
    ratingVotes: int
    ratingSource: str


class EpisodeView(RatingFields):
    id: str
    playCount: int
    path: str
    filename: str
    missing: bool
    season: int
    episode: int
    label: str
    numberText: str
    hasProgress: bool
    finished: bool
    partial: bool
    percentInt: int
    state: str
    stateLabel: str
    buttonLabel: str
    actionRestart: bool
    progressPercent: int
    progressText: str
    green: bool
    stillUrl: str
    episodeTitle: str
    concealed: NotRequired[bool]
    revealed: NotRequired[bool]


class SeasonView(TypedDict):
    season: int
    label: str
    episodeCount: int
    watchedCount: int
    progressText: str
    episodes: list[EpisodeView]


class ShowActions(TypedDict):
    primaryLabel: str
    primaryPath: str
    restartLabel: str
    restartPath: str


class ProgressView(ShowActions):
    activePath: str
    activeLabel: str
    activeSeason: int
    position: float
    duration: float
    percent: float
    percentInt: int
    finished: bool
    finishedCount: int
    remaining: float
    remainingLabel: str
    remainingSeconds: float
    resumeKind: str
    resumePath: str
    resumePosition: float
    nextPath: str
    nextLabel: str
    primaryKind: str
    shortPrimary: str
    statusLine: str
    cardStatus: str
    caption: str
    percentBar: int
    barGreen: bool
    showNext: bool
    positionText: str
    durationText: str


class ShowView(ShowActions):
    id: str
    folder: str
    kind: str
    missing: bool
    fileless: bool
    tmdbRef: str
    catalogRef: str
    watched: bool
    personalRating: int
    playCount: int
    kindLabel: str
    displayTitle: str
    originalTitle: str
    overview: str
    metaAvailable: bool
    year: int
    yearText: str
    hasYear: bool
    rating: float
    ratingText: str
    hasRating: bool
    genres: list[str]
    genresText: str
    posterUrl: str
    backdropUrl: str
    hue: int
    initials: str
    hasPoster: bool
    hasBackdrop: bool
    episodeCount: int
    added: float
    episodeCountText: str
    seasonCount: int
    seasonCountText: str
    watchedCount: int
    startedCount: int
    hasProgress: bool
    updated: float
    progress: ProgressView | None
    seasons: list[SeasonView]
