"""Window signals and QML container types. Controllers receive only bound notifications."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, cast

from PySide6.QtCore import QObject, Signal, SignalInstance

if TYPE_CHECKING:
    from bridge import ControlBridge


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
