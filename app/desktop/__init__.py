"""Window signals and shared catalog, navigation and playback state."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, cast

from PySide6.QtCore import QObject, QTimer, Signal, SignalInstance

from i18n import tr
from library import CatalogSnapshot, LibraryRoot, LibraryShow
from library.progress import resume_position
from media import CatalogIndex, PlaybackLink, end_threshold, normalize_key
from playback import PlayerState
from views import PlayerView, ShowView

if TYPE_CHECKING:
    from bridge import ControlBridge
    from library.presentation import LibraryRows
    from library.storage import DeletionPlan

class RefreshTrigger(QObject):
    requested = Signal()

class WindowEvents:
    """Bind the Qt signals once, without retaining the bridge as a dependency."""
    def __init__(self, bridge: ControlBridge) -> None:
        self.page_changed: Final[SignalInstance] = bridge.pageChanged
        self.nav_section_changed: Final[SignalInstance] = bridge.navSectionChanged
        self.search_changed: Final[SignalInstance] = bridge.searchChanged
        self.header_changed: Final[SignalInstance] = bridge.headerChanged
        self.continue_shows_changed: Final[SignalInstance] = bridge.continueShowsChanged
        self.library_shows_changed: Final[SignalInstance] = bridge.libraryShowsChanged
        self.storage_changed: Final[SignalInstance] = bridge.storageChanged
        self.counts_changed: Final[SignalInstance] = bridge.countsChanged
        self.selected_show_changed: Final[SignalInstance] = bridge.selectedShowChanged
        self.status_changed: Final[SignalInstance] = bridge.statusChanged
        self.meta_changed: Final[SignalInstance] = bridge.metaChanged
        self.loading_changed: Final[SignalInstance] = bridge.loadingChanged
        self.library_error_changed: Final[SignalInstance] = bridge.libraryErrorChanged
        self.busy_changed: Final[SignalInstance] = bridge.busyChanged
        self.toast: Final[SignalInstance] = bridge.toast
        self.checks_finished: Final[SignalInstance] = bridge.checksFinished
        self.scan_finished: Final[SignalInstance] = bridge._scanFinished
        self.status_finished: Final[SignalInstance] = bridge._statusFinished
        self.cache_finished: Final[SignalInstance] = bridge._cacheFinished
        self.roots_changed: Final[SignalInstance] = bridge.rootsChanged
        self.scan_active_changed: Final[SignalInstance] = bridge.scanActiveChanged
        self.title_suggestions: Final[SignalInstance] = bridge.titleSuggestions
        self.player_changed: Final[SignalInstance] = bridge.playerChanged
        self.play_finished: Final[SignalInstance] = bridge.playFinished
        self.quit_finished: Final[SignalInstance] = bridge.quitFinished
        self.command_finished: Final[SignalInstance] = bridge._commandFinished
        self.picture_applied: Final[SignalInstance] = bridge._pictureApplied
        self.player_panel_changed: Final[SignalInstance] = bridge.playerPanelChanged
        self.sliders_reset: Final[SignalInstance] = bridge.slidersReset
        self.theme_changed: Final[SignalInstance] = bridge.themeChanged
        self.language_changed: Final[SignalInstance] = bridge.languageChanged
        self.options_changed: Final[SignalInstance] = bridge.optionsChanged
        self.filters_changed: Final[SignalInstance] = bridge.filtersChanged
        self.filter_selection_changed: Final[SignalInstance] = bridge.filterSelectionChanged
        self.activity_changed: Final[SignalInstance] = bridge.activityChanged
        self.countdown_changed: Final[SignalInstance] = bridge.countdownChanged

# Qt accepts type names for container types. Its Python stubs only describe classes.
QVARIANT_MAP = cast(type, "QVariantMap")
QVARIANT_LIST = cast(type, "QVariantList")
QSTRING_LIST = cast(type, "QStringList")

@dataclass(slots=True)
class Lifetime:
    closing: bool = False

@dataclass(frozen=True, slots=True)
class WindowContext:
    """Per-window signaling, diagnostics and worker lifetime. No reference to the bridge."""

    events: WindowEvents
    logger: logging.Logger
    lifetime: Lifetime

@dataclass
class ScanState:
    lifetime: Lifetime
    timer: QTimer | None = None
    asynchronous: bool = False
    active: bool = False
    progress_mtime: tuple = ()
    metadata_generation: int = -1
    fetching_metadata: bool = False
    rescan_busy: bool = False
    refresh_busy: bool = False
    library_error: str = ""
    loading: bool = True
    views_pending: bool = False

    def schedule(self, delay_ms: int = 500) -> None:
        if self.lifetime.closing:
            return
        if self.timer is not None:
            self.timer.start(max(0, int(delay_ms)))

@dataclass(slots=True)
class CatalogState:
    settings: dict[str, Any]
    rows: LibraryRows
    snapshot: CatalogSnapshot | None = None
    index: CatalogIndex = field(default_factory=CatalogIndex)
    all_cards: list[ShowView] = field(default_factory=list)
    cards: dict[str, ShowView] = field(default_factory=dict)
    continue_cards: list[ShowView] = field(default_factory=list)
    visible_cards: list[ShowView] = field(default_factory=list)
    revision: int | None = None
    storage_revision: int | None = None
    roots: list[LibraryRoot] = field(default_factory=list)
    revealed: set[str] = field(default_factory=set)
    available_filters: dict[str, list[str]] = field(default_factory=dict)
    counts: dict[str, Any] = field(
        default_factory=lambda: {"continue": 0, "series": 0, "anime": 0, "movie": 0, "all": 0, "missing": {}})

    @property
    def shows(self) -> dict[str, LibraryShow]:
        return self.index.shows

    @property
    def playable(self) -> dict[str, PlaybackLink]:
        return self.index.playable

    @property
    def retained(self) -> dict[str, tuple[str, str]]:
        return self.index.retained

    def resume_target(self, path: str) -> tuple[float, PlaybackLink | None]:
        episode_match = self.playable.get(normalize_key(path))
        if not episode_match:
            return 0.0, None
        return resume_position(episode_match["episode"], end_threshold(self.settings)), episode_match

@dataclass(slots=True)
class NavigationState:
    page: str
    nav_section: str = field(init=False)
    return_page: str = field(init=False)
    header_title: str = field(init=False)
    header_subtitle: str = field(default_factory=lambda: tr("Загрузка библиотеки…"))
    search: str = ""
    selected_id: str = ""
    selected_view: ShowView | None = None
    selected_filters: dict[str, str] = field(default_factory=dict)
    pending_deletion: tuple[str, DeletionPlan] | None = None

    def __post_init__(self):
        self.nav_section = self.return_page = self.page
        self.header_title = tr("Продолжить просмотр") if self.page == "continue" else tr("Вся библиотека")

@dataclass(slots=True)
class PlaybackSession:
    raw: PlayerState
    view: PlayerView
    busy: bool = False
    busy_text: str = ""
    level_path: tuple | str = ""
    style_path: str = ""
    picture_file: tuple[str, str, int | None] | None = None
    track_path: str = ""
    rating_player_key: str = ""

@dataclass(frozen=True, slots=True)
class ViewState:
    """The four live records shared by components that coordinate multiple views."""

    catalog: CatalogState
    location: NavigationState
    scan: ScanState
    session: PlaybackSession
