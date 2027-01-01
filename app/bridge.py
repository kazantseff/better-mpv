"""Qt interface for the desktop. Domain behavior lives in the injected controllers."""

from __future__ import annotations

import logging
from collections.abc import Callable
from functools import partial
from typing import Any, Concatenate, ParamSpec, TypeVar

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QImageReader

from config import APP_VERSION
from desktop import QSTRING_LIST, QVARIANT_LIST, QVARIANT_MAP, WindowEvents
from desktop.application import Desktop

def view(kind: type, read: Callable[[Desktop], Any], notify: Signal) -> Property:
    return Property(kind, lambda bridge: read(bridge.components), notify=notify)

R = TypeVar("R")
P = ParamSpec("P")

def action(name: str, target: Callable[[Desktop], Callable[P, R]], *args: type,
           result: type | None = None) -> Callable[Concatenate[ControlBridge, P], R]:
    """Expose a controller method as a Qt slot on this window's bridge."""
    def invoke(bridge: ControlBridge, /, *values: P.args, **kwargs: P.kwargs) -> R:
        return target(bridge.components)(*values, **kwargs)

    invoke.__name__ = name
    Slot(*args, result=result)(invoke)
    return invoke

def command(name: str, action_name: str) -> Callable[[ControlBridge], None]:
    return action(name, lambda app: partial(app.commands.send, action_name))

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
    _pictureApplied = Signal(str, object)
    playerPanelChanged = Signal()
    boostChanged = Signal()
    slidersReset = Signal()
    themeChanged = Signal()
    languageChanged = Signal()
    optionsChanged = Signal()
    filtersChanged = Signal()
    filterSelectionChanged = Signal()
    activityChanged = Signal()
    countdownChanged = Signal()

    def __init__(self, config_dir: str | None = None, state_dir: str | None = None, mpv_exe: str | None = None,
                 extra_args: list[str] | None = None, logger: logging.Logger | None = None,
                 parent: QObject | None = None, external_pipe: str | None = None):
        super().__init__(parent)
        self.components = Desktop(parent=self, events=WindowEvents(self), config_dir=config_dir, state_dir=state_dir,
                                  mpv_exe=mpv_exe, extra_args=extra_args, logger=logger, external_pipe=external_pipe)
        self.settings = self.components.settings
        self.logger = self.components.logger
        self.player_manager = self.components.player_manager
        self.library = self.components.library
        self.journal = self.components.journal
        self.tmdb = self.components.tmdb
        self.enable_async_scans = self.components.scans.enable_async_scans
        self.enable_async_commands = self.components.commands.enable_async_commands
        self._connect_signals()

    def initialize(self) -> None:
        self.components.loop.initialize()

    def _connect_signals(self) -> None:
        self.checksFinished.connect(self._on_checks_finished)
        self._scanFinished.connect(self._on_scan_finished)
        self._cacheFinished.connect(self._finish_cache_clear)
        self._statusFinished.connect(self._on_status_finished)
        self.playFinished.connect(self._on_play_finished)
        self.quitFinished.connect(self._on_quit_finished)
        self._commandFinished.connect(self._on_command_finished)
        self._pictureApplied.connect(self._remember_picture)
        self.playerChanged.connect(self._notify_panel)
        self.components.controls.boost_changed.connect(self.boostChanged)
        self.pageChanged.connect(self.components.controls.cancel_hold)
        self.busyChanged.connect(self._discard_obsolete_commands)

    page = view(str, lambda app: app.location.page, pageChanged)
    navSection = view(str, lambda app: app.location.nav_section, navSectionChanged)
    search = view(str, lambda app: app.location.search, searchChanged)
    headerTitle = view(str, lambda app: app.location.header_title, headerChanged)
    headerSubtitle = view(str, lambda app: app.location.header_subtitle, headerChanged)
    continueShows = view(QVARIANT_LIST, lambda app: app.catalog.continue_cards, continueShowsChanged)
    libraryShows = view(QVARIANT_LIST, lambda app: app.catalog.visible_cards, libraryShowsChanged)
    counts = view(QVARIANT_MAP, lambda app: app.catalog.counts, countsChanged)
    selectedShow = view(QVARIANT_MAP, lambda app: app.location.selected_view or {}, selectedShowChanged)
    status = view(QVARIANT_MAP, lambda app: app.status_page.report, statusChanged)
    metaFetching = view(bool, lambda app: app.scan_state.fetching_metadata, metaChanged)
    loading = view(bool, lambda app: app.scan_state.loading, loadingChanged)
    libraryError = view(str, lambda app: app.scan_state.library_error, libraryErrorChanged)
    refreshBusy = view(bool, lambda app: app.scan_state.refresh_busy, busyChanged)
    rescanBusy = view(bool, lambda app: app.scan_state.rescan_busy, busyChanged)
    checksBusy = view(bool, lambda app: app.status_page.checks_busy, busyChanged)
    cacheBusy = view(str, lambda app: app.cleanup.cache_busy, busyChanged)
    playerBusy = view(bool, lambda app: app.session.busy, busyChanged)
    busyText = view(str, lambda app: app.session.busy_text, busyChanged)
    version = Property(str, lambda self: APP_VERSION, constant=True)
    player = view(QVARIANT_MAP, lambda app: app.session.view, playerChanged)
    recommendations = Property(QObject, lambda self: self.components.recommendations, constant=True)
    titleImport = Property(QObject, lambda self: self.components.title_import, constant=True)
    libraryRows = Property(QObject, lambda self: self.components.catalog.rows, constant=True)
    librarySize = view(int, lambda app: len(app.catalog.visible_cards), libraryShowsChanged)
    playableLibrarySize = view(int, lambda app: app.views.cards.playable_library_size, libraryShowsChanged)
    latestCard = view(QVARIANT_MAP, lambda app: app.views.cards.continue_card(0), continueShowsChanged)
    selectedOverview = view(QVARIANT_MAP, lambda app: app.views.cards.selected_overview, selectedShowChanged)
    storage = view(QVARIANT_MAP, lambda app: app.storage_actions.storage, storageChanged)
    libraryRoots = view(QVARIANT_LIST, lambda app: app.folders.library_roots, rootsChanged)
    scanActive = view(bool, lambda app: app.folders.scan_active, scanActiveChanged)
    statusOverview = view(QVARIANT_MAP, lambda app: app.status_page.status_overview, statusChanged)
    releases = Property(QObject, lambda self: self.components.calendar, constant=True)
    playbackSummary = view(QVARIANT_MAP, lambda app: app.now_playing.playback_summary, playerChanged)
    playerTime = view(QVARIANT_MAP, lambda app: app.now_playing.player_time, playerChanged)
    playerPanel = view(QVARIANT_MAP, lambda app: app.now_playing.player_panel, playerPanelChanged)
    playerIndicator = view(QVARIANT_MAP, lambda app: app.now_playing.playback_summary, playerPanelChanged)
    embeddedVideo = view(bool, lambda app: app.controls.embedded_video, playerPanelChanged)
    boostRate = view(int, lambda app: app.controls.boost_rate, boostChanged)
    following = view(QSTRING_LIST, lambda app: app.preferences.following, optionsChanged)
    languageId = view(str, lambda app: app.preferences.language_id, languageChanged)
    translations = view(QVARIANT_MAP, lambda app: app.preferences.translations, languageChanged)
    themeId = view(str, lambda app: app.preferences.theme_id, themeChanged)
    features = view(QVARIANT_MAP, lambda app: app.preferences.features, optionsChanged)
    subtitleStyle = view(QVARIANT_MAP, lambda app: app.styles.subtitle_style, optionsChanged)
    rewindSeconds = view(int, lambda app: app.preferences.rewind_seconds, optionsChanged)
    autoplay = view(bool, lambda app: app.autoplay_actions.autoplay, optionsChanged)
    countdown = view(QVARIANT_MAP, lambda app: app.autoplay_actions.countdown, countdownChanged)
    history = view(QVARIANT_MAP, lambda app: app.history_actions.history, activityChanged)
    statistics = view(QVARIANT_MAP, lambda app: app.history_actions.statistics, activityChanged)
    recordedYears = view(QVARIANT_LIST, lambda app: app.history_actions.recorded_years, activityChanged)
    collections = view(QVARIANT_MAP, lambda app: app.views.grid.collections, optionsChanged)
    filters = view(QVARIANT_MAP, lambda app: app.location.selected_filters, filtersChanged)
    facets = view(QVARIANT_MAP, lambda app: app.catalog.available_filters, filtersChanged)

    libraryCard = action("libraryCard", lambda app: app.views.cards.library_card, int, result=QVARIANT_MAP)
    continueCard = action("continueCard", lambda app: app.views.cards.continue_card, int, result=QVARIANT_MAP)
    selectedEpisode = action("selectedEpisode", lambda app: app.views.cards.selected_episode, int, int,
                             result=QVARIANT_MAP)
    revealEpisode = action("revealEpisode", lambda app: app.navigation.reveal_episode, str)
    missingTitles = action("missingTitles", lambda app: app.storage_actions.missing_titles, result=QVARIANT_LIST)
    removeMissingTitles = action("removeMissingTitles", lambda app: app.storage_actions.remove_missing_titles,
                                 QSTRING_LIST, bool)
    prepareDeletion = action("prepareDeletion", lambda app: app.storage_actions.prepare_deletion, str,
                             result=QVARIANT_MAP)
    cancelDeletion = action("cancelDeletion", lambda app: app.views.pages.cancel_deletion)
    confirmDeletion = action("confirmDeletion", lambda app: app.storage_actions.confirm_deletion, str)
    configuredFolders = action("configuredFolders", lambda app: app.folders.configured_folders, result=QVARIANT_LIST)
    folderUrl = action("folderUrl", lambda app: app.folders.folder_url, str, result=QUrl)
    selectedFolder = action("selectedFolder", lambda app: app.folders.selected_folder, QUrl, result=QVARIANT_MAP)
    saveLibraryFolders = action("saveLibraryFolders", lambda app: app.folders.save_library_folders, QVARIANT_LIST,
                                result=str)
    introEntry = action("introEntry", lambda app: app.status_page.intro_entry, int, result=QVARIANT_MAP)

    @Slot(QUrl, result=int)
    def artworkWidth(self, source: QUrl) -> int:
        # Only the visible banner needs the local image header. Qt still decodes asynchronously.
        if not source.isLocalFile():
            return 0
        return max(0, QImageReader(source.toLocalFile()).size().width())

    @Slot(object, object, str)
    def _on_scan_finished(self, reasons: set[str], result: Any, error: str) -> None:
        return self.components.scans.finish_scan(reasons, result, error)

    navigate = action("navigate", lambda app: app.navigation.navigate, str)
    removeEntry = action("removeEntry", lambda app: app.entries.remove_entry, str)
    rateTitle = action("rateTitle", lambda app: app.entries.rate_title, str, int)
    cancelSuggestions = action("cancelSuggestions", lambda app: app.views.lookups.cancel_suggestions)
    suggestTitles = action("suggestTitles", lambda app: app.views.lookups.suggest_titles, str, str, result=int)
    fixMatch = action("fixMatch", lambda app: app.entries.fix_match, str, str, result=str)

    @Slot(str, str, str, bool, int, str, result=str)
    @Slot(str, str, str, int, int, str, str, str, result=str)
    def saveEntry(self, key, kind, title, watch_count, score, tmdb_ref="", pick_key="", why=""):
        return self.components.entries.save_entry(key, kind, title, watch_count, score, tmdb_ref, pick_key, why)

    openShow = action("openShow", lambda app: app.navigation.open_show, str)
    openCurrentShow = action("openCurrentShow", lambda app: app.navigation.open_current_show)
    requestSeasonRatings = action("requestSeasonRatings", lambda app: app.views.lookups.request_season_ratings, int)
    goBack = action("goBack", lambda app: app.navigation.go_back)
    visitHistory = action("visitHistory", lambda app: app.navigation.visit_history, bool)
    setSearch = action("setSearch", lambda app: app.navigation.set_search, str)
    clearSearch = action("clearSearch", lambda app: app.navigation.clear_search)
    openTrackerSearch = action("openTrackerSearch", lambda app: app.navigation.open_tracker_search, str, str,
                               result=bool)
    openTrackerForShow = action("openTrackerForShow", lambda app: app.navigation.open_tracker_for_show, str, str,
                                result=bool)
    openTrackerForCurrent = action("openTrackerForCurrent", lambda app: app.navigation.open_tracker_for_current, str,
                                   result=bool)
    manualRefresh = action("manualRefresh", lambda app: app.scans.manual_refresh)
    rescan = action("rescan", lambda app: app.scans.rescan)
    clearCache = action("clearCache", lambda app: app.cleanup.clear_cache, str)

    @Slot(str, str, object)
    def _finish_cache_clear(self, target: str, error: str, cleared: list[str]) -> None:
        return self.components.cleanup.finish_cache_clear(target, error, cleared)

    checkApis = action("checkApis", lambda app: app.status_page.check_apis)

    def _on_checks_finished(self, result: dict[str, Any]) -> None:
        return self.components.status_page.on_checks_finished(result)

    @Slot(object)
    def _on_status_finished(self, status: dict[str, Any] | None) -> None:
        return self.components.status_page.on_status_finished(status)

    shutdown = action("shutdown", lambda app: app.shutdown)
    clearMpvOsd = action("clearMpvOsd", lambda app: app.connection.clear_mpv_osd)
    playbackEpisodes = action("playbackEpisodes", lambda app: app.now_playing.playback_episodes, result=QVARIANT_LIST)

    def _notify_panel(self) -> None:
        # Position updates can reuse artwork, menus and tracks.
        return self.components.now_playing.notify_panel()

    @Slot(bool, str)
    def _on_play_finished(self, ok: bool, message: str) -> None:
        return self.components.playback.on_play_finished(ok, message)

    playShow = action("playShow", lambda app: app.playback.play_show, str)
    playShowNext = action("playShowNext", lambda app: app.playback.play_show_next, str)
    playEpisode = action("playEpisode", lambda app: app.playback.play_episode, str, str, bool)
    playAfterOutro = action("playAfterOutro", lambda app: app.playback.play_after_outro, str)
    launchPlayer = action("launchPlayer", lambda app: app.playback.launch_player)
    quitMpv = action("quitMpv", lambda app: app.playback.quit_mpv)

    def _on_quit_finished(self) -> None:
        return self.components.playback.on_quit_finished()

    def _discard_obsolete_commands(self) -> None:
        return self.components.commands.discard_obsolete_commands()

    @Slot(str, str)
    def _on_command_finished(self, action: str, error: str) -> None:
        return self.components.commands.on_command_finished(action, error)

    @Slot(str, object)
    def _remember_picture(self, action: str, state: dict) -> None:
        self.components.styles.remember_picture(action, state)

    videoKey = action("videoKey", lambda app: app.controls.video_key, str)
    setSpeed = action("setSpeed", lambda app: app.controls.set_speed, float)
    fastForward = action("fastForward", lambda app: app.controls.fast_forward, bool)
    bindPlaybackKeys = action("bindPlaybackKeys", lambda app: app.controls.bind_playback_keys, QObject)
    togglePause = command("togglePause", "play_pause")

    @Slot(float)
    def seek(self, position: float) -> None:
        self.components.commands.send("seek", {"position": float(position)})

    @Slot(float)
    def seekBy(self, delta: float) -> None:
        self.components.commands.send("seek_by", {"delta": float(delta)})

    @Slot(float)
    def setVolume(self, value: float) -> None:
        self.components.commands.send("volume", {"value": float(value)})

    @Slot(float)
    def adjustVolume(self, delta: float) -> None:
        self.components.commands.send("volume_by", {"delta": delta})

    toggleMute = command("toggleMute", "mute_toggle")
    selectAudio = action("selectAudio", lambda app: app.controls.select_audio, int)
    selectSubtitle = action("selectSubtitle", lambda app: app.controls.select_subtitle, str)
    toggleSubtitles = command("toggleSubtitles", "subtitles_toggle")
    playerAction = action("playerAction", lambda app: app.controls.player_action, str)
    setShader = action("setShader", lambda app: app.controls.set_shader, str)
    toggleDeband = command("toggleDeband", "deband")
    skipAccept = command("skipAccept", "skip_accept")
    skipCancel = command("skipCancel", "skip_cancel")
    nextEpisode = action("nextEpisode", lambda app: app.controls.next_episode)
    followReleases = action("followReleases", lambda app: app.preferences.follow_releases, str, bool)
    setLanguage = action("setLanguage", lambda app: app.options.set_language, str)
    setTheme = action("setTheme", lambda app: app.preferences.set_theme, str)
    setFeature = action("setFeature", lambda app: app.options.set_feature, str, bool)
    normalizeAudio = action("normalizeAudio", lambda app: app.options.normalize_audio, bool)
    subtitleDelay = action("subtitleDelay", lambda app: app.styles.subtitle_delay, float)
    saveSubtitles = action("saveSubtitles", lambda app: app.options.save_subtitles, str, int, str, int, int)
    setRewind = action("setRewind", lambda app: app.preferences.set_rewind, int)
    setAutoplay = action("setAutoplay", lambda app: app.autoplay_actions.set_autoplay, bool)
    countdownAction = action("countdownAction", lambda app: app.autoplay_actions.countdown_action, bool)
    forgetTracks = action("forgetTracks", lambda app: app.tracks.forget_tracks, str)
    moreHistory = action("moreHistory", lambda app: app.history_actions.more_history)
    removeHistory = action("removeHistory", lambda app: app.history_actions.remove_history, str, str, bool)
    annualReport = action("annualReport", lambda app: app.history_actions.annual_report, int, result=QVARIANT_MAP)
    markProgress = action("markProgress", lambda app: app.history_actions.mark_progress, str, str, int, bool)
    editCollection = action("editCollection", lambda app: app.views.grid.edit_collection, str, str, str, result=bool)
    setFilter = action("setFilter", lambda app: app.views.grid.set_filter, str, str)
