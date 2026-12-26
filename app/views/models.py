"""Fields published to QML. Only this boundary uses Qt property spelling."""

from typing import NotRequired, TypedDict

from playback.state import PlayerState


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


class ShowMetadataView(TypedDict):
    catalogRef: str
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


class ShowView(ShowActions, ShowMetadataView):
    id: str
    folder: str
    kind: str
    missing: bool
    fileless: bool
    tmdbRef: str
    watched: bool
    personalRating: int
    playCount: int
    kindLabel: str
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


class TrackView(TypedDict):
    id: int | str | None
    type: str
    lang: str
    langLabel: str
    title: str
    name: str
    note: str
    selected: bool
    external: bool
    default: bool
    forced: bool


class NextEpisodeView(TypedDict):
    path: str
    label: str
    title: str
    filename: str


class CurrentFileView(RatingFields):
    path: str
    filename: str
    showId: str
    showTitle: str
    folder: str
    kind: str
    kindLabel: str
    label: str
    season: int
    episodeNumber: int
    inLibrary: bool
    posterUrl: str
    backdropUrl: str
    hue: int
    initials: str
    next: NextEpisodeView | None
    stillUrl: str
    episodeTitle: str
    originalTitle: str
    yearText: str
    hasYear: bool
    metaAvailable: bool
    subtitle: str


class PlayerView(PlayerState):
    playerState: str
    hasCurrent: bool
    current: CurrentFileView | None
    audioTracks: list[TrackView]
    subTracks: list[TrackView]
    subsAnySelected: bool
    subVisibility: bool
    playlistCount: int
    playlistPos: int
    nextAvailable: bool
    nextLabel: str
    nextPath: str
    skipActive: bool
    skipKind: str
    skipText: str
    blurOn: bool
    levelsOn: bool
    nightOn: bool
    sleepActive: bool
    sleepRemaining: int
    sleepText: str
    volumeInt: int
    volumeText: str
    muted: bool
    positionText: str
    remainingText: str
    durationText: str
