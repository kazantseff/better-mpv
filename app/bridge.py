"""Qt interface for the desktop. Domain behavior lives in the injected controllers."""

from __future__ import annotations

import logging
from typing import Any, cast

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot

from config import APP_VERSION
from desktop.application import Desktop
from desktop.events import WindowEvents

# Qt accepts type names for container types. Its Python stubs only describe classes.
QVARIANT_MAP = cast(type, "QVariantMap")
QVARIANT_LIST = cast(type, "QVariantList")
QSTRING_LIST = cast(type, "QStringList")


class ControlBridge(QObject):
    pageChanged = Signal()
    navSectionChanged = Signal()
    searchChanged = Signal()
    headerChanged = Signal()
    continueShowsChanged = Signal()
    libraryShowsChanged = Signal()
    storageChanged = Signal()
    countsChanged = Signal()
    selectedShowChanged = Signal()
    statusChanged = Signal()
    metaChanged = Signal()
    loadingChanged = Signal()
    libraryErrorChanged = Signal()
    busyChanged = Signal()
    toast = Signal(str, str)
    checksFinished = Signal(object)
    _scanFinished = Signal(object, object, str)
    _statusFinished = Signal(object)
    _cacheFinished = Signal(str, str, object)
    rootsChanged = Signal()
    scanActiveChanged = Signal()
    titleSuggestions = Signal(int, QVARIANT_LIST, str)
    playerChanged = Signal()
    playFinished = Signal(bool, str)
    quitFinished = Signal()
    _commandFinished = Signal(str, str)
    playerPanelChanged = Signal()
    slidersReset = Signal()
    themeChanged = Signal()
    languageChanged = Signal()
    optionsChanged = Signal()
    filtersChanged = Signal()
    filterSelectionChanged = Signal()
    activityChanged = Signal()
    countdownChanged = Signal()

    def __init__(
        self,
        config_dir: str | None = None,
        state_dir: str | None = None,
        mpv_exe: str | None = None,
        extra_args: list[str] | None = None,
        logger: logging.Logger | None = None,
        parent: QObject | None = None,
        external_pipe: str | None = None,
    ):
        super().__init__(parent)
        self.components = Desktop(
            parent=self,
            events=self._window_events(),
            config_dir=config_dir,
            state_dir=state_dir,
            mpv_exe=mpv_exe,
            extra_args=extra_args,
            logger=logger,
            external_pipe=external_pipe,
        )
        self.settings = self.components.settings
        self.logger = self.components.logger
        self.player_manager = self.components.player_manager
        self.library = self.components.library
        self.journal = self.components.journal
        self.tmdb = self.components.tmdb
        self._connect_signals()

    def _window_events(self) -> WindowEvents:
        return WindowEvents(
            page_changed=self.pageChanged,
            nav_section_changed=self.navSectionChanged,
            search_changed=self.searchChanged,
            header_changed=self.headerChanged,
            continue_shows_changed=self.continueShowsChanged,
            library_shows_changed=self.libraryShowsChanged,
            storage_changed=self.storageChanged,
            counts_changed=self.countsChanged,
            selected_show_changed=self.selectedShowChanged,
            status_changed=self.statusChanged,
            meta_changed=self.metaChanged,
            loading_changed=self.loadingChanged,
            library_error_changed=self.libraryErrorChanged,
            busy_changed=self.busyChanged,
            toast=self.toast,
            checks_finished=self.checksFinished,
            scan_finished=self._scanFinished,
            status_finished=self._statusFinished,
            cache_finished=self._cacheFinished,
            roots_changed=self.rootsChanged,
            scan_active_changed=self.scanActiveChanged,
            title_suggestions=self.titleSuggestions,
            player_changed=self.playerChanged,
            play_finished=self.playFinished,
            quit_finished=self.quitFinished,
            command_finished=self._commandFinished,
            player_panel_changed=self.playerPanelChanged,
            sliders_reset=self.slidersReset,
            theme_changed=self.themeChanged,
            language_changed=self.languageChanged,
            options_changed=self.optionsChanged,
            filters_changed=self.filtersChanged,
            filter_selection_changed=self.filterSelectionChanged,
            activity_changed=self.activityChanged,
            countdown_changed=self.countdownChanged,
        )

    def _connect_signals(self) -> None:
        self.checksFinished.connect(self._on_checks_finished)
        self._scanFinished.connect(self._on_scan_finished)
        self._cacheFinished.connect(self._finish_cache_clear)
        self._statusFinished.connect(self._on_status_finished)
        self.playFinished.connect(self._on_play_finished)
        self.quitFinished.connect(self._on_quit_finished)
        self._commandFinished.connect(self._on_command_finished)
        self.playerChanged.connect(self._notify_panel)
        self.busyChanged.connect(self._discard_obsolete_commands)

    page = Property(str, lambda self: self.components.location.page, notify=pageChanged)
    navSection = Property(str, lambda self: self.components.location.nav_section, notify=navSectionChanged)
    search = Property(str, lambda self: self.components.location.search, notify=searchChanged)
    headerTitle = Property(str, lambda self: self.components.location.header_title, notify=headerChanged)
    headerSubtitle = Property(
        str, lambda self: self.components.location.header_subtitle, notify=headerChanged
    )
    continueShows = Property(
        QVARIANT_LIST, lambda self: self.components.catalog.continue_cards, notify=continueShowsChanged
    )
    libraryShows = Property(
        QVARIANT_LIST, lambda self: self.components.catalog.visible_cards, notify=libraryShowsChanged
    )
    counts = Property(QVARIANT_MAP, lambda self: self.components.catalog.counts, notify=countsChanged)
    selectedShow = Property(
        QVARIANT_MAP, lambda self: self.components.location.selected_view or {}, notify=selectedShowChanged
    )
    status = Property(QVARIANT_MAP, lambda self: self.components.status_page.report, notify=statusChanged)
    metaFetching = Property(
        bool, lambda self: self.components.scan_state.fetching_metadata, notify=metaChanged
    )
    loading = Property(bool, lambda self: self.components.scan_state.loading, notify=loadingChanged)
    libraryError = Property(
        str, lambda self: self.components.scan_state.library_error, notify=libraryErrorChanged
    )
    refreshBusy = Property(bool, lambda self: self.components.scan_state.refresh_busy, notify=busyChanged)
    rescanBusy = Property(bool, lambda self: self.components.scan_state.rescan_busy, notify=busyChanged)
    checksBusy = Property(bool, lambda self: self.components.status_page.checks_busy, notify=busyChanged)
    cacheBusy = Property(str, lambda self: self.components.cleanup.cache_busy, notify=busyChanged)
    playerBusy = Property(bool, lambda self: self.components.session.busy, notify=busyChanged)
    busyText = Property(str, lambda self: self.components.session.busy_text, notify=busyChanged)
    version = Property(str, lambda self: APP_VERSION, constant=True)
    player = Property(QVARIANT_MAP, lambda self: self.components.session.view, notify=playerChanged)
    recommendations = Property(QObject, lambda self: self.components.recommendations, constant=True)
    libraryRows = Property(QObject, lambda self: self.components.cards.library_rows, constant=True)
    librarySize = Property(int, lambda self: self.components.cards.library_size, notify=libraryShowsChanged)
    latestCard = Property(
        QVARIANT_MAP, lambda self: self.components.cards.latest_card, notify=continueShowsChanged
    )
    selectedOverview = Property(
        QVARIANT_MAP, lambda self: self.components.cards.selected_overview, notify=selectedShowChanged
    )
    storage = Property(
        QVARIANT_MAP, lambda self: self.components.storage_actions.storage, notify=storageChanged
    )
    libraryRoots = Property(
        QVARIANT_LIST, lambda self: self.components.folders.library_roots, notify=rootsChanged
    )
    scanActive = Property(bool, lambda self: self.components.folders.scan_active, notify=scanActiveChanged)
    statusOverview = Property(
        QVARIANT_MAP, lambda self: self.components.status_page.status_overview, notify=statusChanged
    )
    releases = Property(QObject, lambda self: self.components.calendar, constant=True)
    playbackSummary = Property(
        QVARIANT_MAP, lambda self: self.components.now_playing.playback_summary, notify=playerChanged
    )
    playerTime = Property(
        QVARIANT_MAP, lambda self: self.components.now_playing.player_time, notify=playerChanged
    )
    playerPanel = Property(
        QVARIANT_MAP, lambda self: self.components.now_playing.player_panel, notify=playerPanelChanged
    )
    playerIndicator = Property(
        QVARIANT_MAP, lambda self: self.components.now_playing.player_indicator, notify=playerPanelChanged
    )
    embeddedVideo = Property(
        bool, lambda self: self.components.controls.embedded_video, notify=playerPanelChanged
    )
    following = Property(
        QSTRING_LIST, lambda self: self.components.preferences.following, notify=optionsChanged
    )
    languageId = Property(str, lambda self: self.components.preferences.language_id, notify=languageChanged)
    translations = Property(
        QVARIANT_MAP, lambda self: self.components.preferences.translations, notify=languageChanged
    )
    themeId = Property(str, lambda self: self.components.preferences.theme_id, notify=themeChanged)
    features = Property(
        QVARIANT_MAP, lambda self: self.components.preferences.features, notify=optionsChanged
    )
    subtitleStyle = Property(
        QVARIANT_MAP, lambda self: self.components.styles.subtitle_style, notify=optionsChanged
    )
    rewindSeconds = Property(
        int, lambda self: self.components.preferences.rewind_seconds, notify=optionsChanged
    )
    autoplay = Property(bool, lambda self: self.components.autoplay_actions.autoplay, notify=optionsChanged)
    countdown = Property(
        QVARIANT_MAP, lambda self: self.components.autoplay_actions.countdown, notify=countdownChanged
    )
    history = Property(
        QVARIANT_MAP, lambda self: self.components.history_actions.history, notify=activityChanged
    )
    statistics = Property(
        QVARIANT_MAP, lambda self: self.components.history_actions.statistics, notify=activityChanged
    )
    recordedYears = Property(
        QVARIANT_LIST, lambda self: self.components.history_actions.recorded_years, notify=activityChanged
    )
    collections = Property(QVARIANT_MAP, lambda self: self.components.grid.collections, notify=optionsChanged)
    filters = Property(QVARIANT_MAP, lambda self: self.components.grid.filters, notify=filtersChanged)
    facets = Property(QVARIANT_MAP, lambda self: self.components.grid.facets, notify=filtersChanged)

    def initialize(self) -> None:
        return self.components.loop.initialize()

    @Slot(int, result=QVARIANT_MAP)
    def libraryCard(self, index: int) -> dict[str, Any]:
        return self.components.cards.library_card(index)

    @Slot(int, result=QVARIANT_MAP)
    def continueCard(self, index: int) -> dict[str, Any]:
        return self.components.cards.continue_card(index)

    @Slot(int, int, result=QVARIANT_MAP)
    def selectedEpisode(self, season_index: int, index: int) -> dict[str, Any]:
        return self.components.cards.selected_episode(season_index, index)

    @Slot(str)
    def revealEpisode(self, path):
        return self.components.navigation.reveal_episode(path)

    @Slot(result=QVARIANT_LIST)
    def missingTitles(self):
        return self.components.storage_actions.missing_titles()

    @Slot(QSTRING_LIST, bool)
    def removeMissingTitles(self, ids, erase):
        return self.components.storage_actions.remove_missing_titles(ids, erase)

    @Slot(str, result=QVARIANT_MAP)
    def prepareDeletion(self, key):
        return self.components.storage_actions.prepare_deletion(key)

    @Slot()
    def cancelDeletion(self):
        return self.components.pages.cancel_deletion()

    @Slot(str)
    def confirmDeletion(self, token):
        return self.components.storage_actions.confirm_deletion(token)

    @Slot(result=QVARIANT_LIST)
    def configuredFolders(self) -> list[dict[str, Any]]:
        # Settings remain accessible before the first successful scan.
        return self.components.folders.configured_folders()

    @Slot(str, result=QUrl)
    def folderUrl(self, path: str) -> QUrl:
        return self.components.folders.folder_url(path)

    @Slot(QUrl, result=QVARIANT_MAP)
    def selectedFolder(self, url: QUrl) -> dict[str, Any]:
        return self.components.folders.selected_folder(url)

    @Slot(QVARIANT_LIST, result=str)
    def saveLibraryFolders(self, folders: list[dict[str, str]]) -> str:
        return self.components.folders.save_library_folders(folders)

    @Slot(int, result=QVARIANT_MAP)
    def introEntry(self, index: int) -> dict[str, Any]:
        return self.components.status_page.intro_entry(index)

    def enable_async_scans(self) -> None:
        return self.components.scans.enable_async_scans()

    @Slot(object, object, str)
    def _on_scan_finished(self, reasons: set[str], result: Any, error: str) -> None:
        return self.components.scans.finish_scan(reasons, result, error)

    @Slot(str)
    def navigate(self, page: str) -> None:
        return self.components.navigation.navigate(page)

    @Slot(str)
    def removeEntry(self, key):
        return self.components.entries.remove_entry(key)

    @Slot(str, int)
    def rateTitle(self, key, score):
        return self.components.entries.rate_title(key, score)

    @Slot()
    def cancelSuggestions(self):
        return self.components.lookups.cancel_suggestions()

    @Slot(str, str, result=int)
    def suggestTitles(self, kind, text):
        return self.components.lookups.suggest_titles(kind, text)

    @Slot(str, str, result=str)
    def fixMatch(self, key, ref):
        return self.components.entries.fix_match(key, ref)

    @Slot(str, str, str, bool, int, str, result=str)
    @Slot(str, str, str, int, int, str, str, str, result=str)
    def saveEntry(self, key, kind, title, watch_count, score, tmdb_ref="", pick_key="", why=""):
        return self.components.entries.save_entry(
            key, kind, title, watch_count, score, tmdb_ref, pick_key, why
        )

    @Slot(str)
    def openShow(self, show_id: str) -> None:
        return self.components.navigation.open_show(show_id)

    @Slot()
    def openCurrentShow(self) -> None:
        return self.components.navigation.open_current_show()

    @Slot(int)
    def requestSeasonRatings(self, season: int) -> None:
        return self.components.lookups.request_season_ratings(season)

    @Slot()
    def goBack(self) -> None:
        return self.components.navigation.go_back()

    @Slot(str)
    def setSearch(self, text: str) -> None:
        return self.components.navigation.set_search(text)

    @Slot()
    def clearSearch(self) -> None:
        return self.components.navigation.clear_search()

    @Slot(str, result=bool)
    def openTrackerSearch(self, query: str) -> bool:
        return self.components.navigation.open_tracker_search(query)

    @Slot(str, result=bool)
    def openTrackerForShow(self, show_id: str) -> bool:
        return self.components.navigation.open_tracker_for_show(show_id)

    @Slot(result=bool)
    def openTrackerForCurrent(self) -> bool:
        return self.components.navigation.open_tracker_for_current()

    @Slot()
    def manualRefresh(self) -> None:
        return self.components.scans.manual_refresh()

    @Slot()
    def rescan(self) -> None:
        return self.components.scans.rescan()

    @Slot(str)
    def clearCache(self, target: str) -> None:
        return self.components.cleanup.clear_cache(target)

    @Slot(str, str, object)
    def _finish_cache_clear(self, target: str, error: str, cleared: list[str]) -> None:
        return self.components.cleanup.finish_cache_clear(target, error, cleared)

    @Slot()
    def checkApis(self) -> None:
        return self.components.status_page.check_apis()

    def _on_checks_finished(self, result: dict[str, Any]) -> None:
        return self.components.status_page.on_checks_finished(result)

    @Slot(object)
    def _on_status_finished(self, status: dict[str, Any] | None) -> None:
        return self.components.status_page.on_status_finished(status)

    @Slot()
    def shutdown(self) -> None:
        return self.components.loop.shutdown()

    @Slot()
    def clearMpvOsd(self) -> None:
        return self.components.connection.clear_mpv_osd()

    @Slot(result=QVARIANT_LIST)
    def playbackEpisodes(self):
        return self.components.now_playing.playback_episodes()

    def _notify_panel(self) -> None:
        # Position updates can reuse artwork, menus and tracks.
        return self.components.now_playing.notify_panel()

    @Slot(bool, str)
    def _on_play_finished(self, ok: bool, message: str) -> None:
        return self.components.playback.on_play_finished(ok, message)

    @Slot(str)
    def playShow(self, show_id: str) -> None:
        return self.components.playback.play_show(show_id)

    @Slot(str)
    def playShowNext(self, show_id: str) -> None:
        return self.components.playback.play_show_next(show_id)

    @Slot(str, str, bool)
    def playEpisode(self, path: str, show_id: str, restart: bool) -> None:
        return self.components.playback.play_episode(path, show_id, restart)

    @Slot()
    def launchPlayer(self) -> None:
        return self.components.playback.launch_player()

    @Slot()
    def quitMpv(self) -> None:
        return self.components.playback.quit_mpv()

    def _on_quit_finished(self) -> None:
        return self.components.playback.on_quit_finished()

    def enable_async_commands(self) -> None:
        return self.components.commands.enable_async_commands()

    def _discard_obsolete_commands(self) -> None:
        return self.components.commands.discard_obsolete_commands()

    @Slot(str, str)
    def _on_command_finished(self, action: str, error: str) -> None:
        return self.components.commands.on_command_finished(action, error)

    @Slot(str)
    def videoKey(self, key: str) -> None:
        return self.components.controls.video_key(key)

    @Slot(float)
    def setSpeed(self, speed):
        return self.components.controls.set_speed(speed)

    @Slot(bool)
    def fastForward(self, held):
        return self.components.controls.fast_forward(held)

    @Slot(QObject)
    def bindPlaybackKeys(self, window):
        return self.components.controls.bind_playback_keys(window)

    @Slot()
    def togglePause(self) -> None:
        return self.components.controls.toggle_pause()

    @Slot(float)
    def seek(self, position: float) -> None:
        return self.components.controls.seek(position)

    @Slot(float)
    def seekBy(self, delta: float) -> None:
        return self.components.controls.seek_by(delta)

    @Slot(float)
    def setVolume(self, value: float) -> None:
        return self.components.controls.set_volume(value)

    @Slot(float)
    def adjustVolume(self, delta: float) -> None:
        return self.components.controls.adjust_volume(delta)

    @Slot()
    def toggleMute(self) -> None:
        return self.components.controls.toggle_mute()

    @Slot(int)
    def selectAudio(self, track_id: int) -> None:
        return self.components.controls.select_audio(track_id)

    @Slot(str)
    def selectSubtitle(self, raw_id: str) -> None:
        return self.components.controls.select_subtitle(raw_id)

    @Slot()
    def toggleSubtitles(self) -> None:
        return self.components.controls.toggle_subtitles()

    @Slot(str)
    def playerAction(self, command: str) -> None:
        return self.components.controls.player_action(command)

    @Slot()
    def skipAccept(self) -> None:
        return self.components.controls.skip_accept()

    @Slot()
    def skipCancel(self) -> None:
        return self.components.controls.skip_cancel()

    @Slot()
    def nextEpisode(self) -> None:
        return self.components.controls.next_episode()

    @Slot(str, bool)
    def followReleases(self, key, follow):
        return self.components.preferences.follow_releases(key, follow)

    @Slot(str)
    def setLanguage(self, code):
        return self.components.options.set_language(code)

    @Slot(str)
    def setTheme(self, theme_id):
        return self.components.preferences.set_theme(theme_id)

    @Slot(str, bool)
    def setFeature(self, key, enabled):
        return self.components.options.set_feature(key, enabled)

    @Slot(bool)
    def normalizeAudio(self, enabled):
        return self.components.options.normalize_audio(enabled)

    @Slot(float)
    def subtitleDelay(self, delay):
        return self.components.styles.subtitle_delay(delay)

    @Slot(str, int, str, int, int)
    def saveSubtitles(self, font, size, color, outline, position):
        return self.components.options.save_subtitles(font, size, color, outline, position)

    @Slot(int)
    def setRewind(self, seconds):
        return self.components.preferences.set_rewind(seconds)

    @Slot(bool)
    def setAutoplay(self, enabled):
        return self.components.autoplay_actions.set_autoplay(enabled)

    @Slot(bool)
    def countdownAction(self, play):
        return self.components.autoplay_actions.countdown_action(play)

    @Slot(str)
    def forgetTracks(self, key):
        return self.components.tracks.forget_tracks(key)

    @Slot()
    def moreHistory(self):
        return self.components.history_actions.more_history()

    @Slot(str, str, bool)
    def removeHistory(self, key, series, all_days):
        return self.components.history_actions.remove_history(key, series, all_days)

    @Slot(int, result=QVARIANT_MAP)
    def annualReport(self, year):
        return self.components.history_actions.annual_report(year)

    @Slot(str, str, int, bool)
    def markProgress(self, key, path, season, watched):
        return self.components.history_actions.mark_progress(key, path, season, watched)

    @Slot(str, str, str, result=bool)
    def editCollection(self, operation, name, value):
        return self.components.grid.edit_collection(operation, name, value)

    @Slot(str, str)
    def setFilter(self, field, value):
        return self.components.grid.set_filter(field, value)
