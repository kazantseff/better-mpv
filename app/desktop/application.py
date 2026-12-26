"""Compose window services once. Each controller receives only its declared dependencies."""

from __future__ import annotations

import logging
import os
import sqlite3
from pathlib import Path

from PySide6.QtCore import QObject

import viewmodel as vm
from config import load_settings
from desktop.cleanup import CacheController
from desktop.events import RefreshTrigger, WindowEvents
from desktop.lifecycle import ApplicationLoop, PlaybackObserver
from desktop.navigation import NavigationController
from desktop.options import SettingsController
from desktop.pages import Headings, Navigator
from desktop.state import (
    CatalogState,
    Lifetime,
    NavigationState,
    PlaybackSession,
    ScanState,
    ViewState,
    WindowContext,
)
from desktop.status import StatusController
from diagnostics import setup_logger
from history.controller import HistoryController
from journal import Journal
from library.cards import CardPresenter, LibraryRows
from library.entries import EntryEditor
from library.grid import LibraryGrid
from library.presentation import CatalogPresenter
from library.scans import ScanController
from library.storage import FolderController, StorageActions
from media import MediaLibrary
from metadata.requests import MetadataRequests
from personal import Preferences
from playback.autoplay import AutoplayController
from playback.controller import PlaybackController, PlayerConnection
from playback.controls import PlaybackControls
from playback.dispatch import CommandDispatcher
from playback.presentation import PlayerPresenter
from playback.titles import MediaTitles
from playback.tracks import PlaybackStyles, TrackPreferences
from player import PlayerError, PlayerManager, default_state
from recommendations import Recommendations
from releases import ReleaseCalendar
from tmdb import MetadataService


class Desktop:
    def __init__(
        self,
        *,
        parent: QObject,
        events: WindowEvents,
        config_dir: str | None,
        state_dir: str | None,
        mpv_exe: str | None,
        extra_args: list[str] | None,
        logger: logging.Logger | None,
        external_pipe: str | None,
    ):
        from config import default_config_dir, default_state_dir

        config_path = os.path.abspath(config_dir) if config_dir else str(default_config_dir())
        state_path = os.path.abspath(state_dir) if state_dir else str(default_state_dir())
        self.settings = load_settings(config_path, state_path)
        self.logger = logger or setup_logger(self.settings["control_dir"])
        self.library = MediaLibrary(self.settings)
        self.journal = Journal(
            self.settings["control_dir"], self.settings.get("watch_time_file"), self.settings
        )
        self.library.repository = self.journal.repository
        self.lifetime = Lifetime()
        self.scan_state = ScanState(self.lifetime)
        self.catalog = CatalogState(self.settings, LibraryRows(parent))
        self.preferences = Preferences(self.catalog, events, self.journal, self.settings)
        self.location = NavigationState(
            "continue" if self.preferences.features["continuePage"] else "library"
        )
        self.tmdb = MetadataService(self.settings)
        self.window = WindowContext(events, self.logger, self.lifetime)
        self.calendar = ReleaseCalendar(
            window=self.window,
            parent=parent,
            location=self.location,
            catalog=self.catalog,
            tmdb=self.tmdb,
            preferences=self.preferences,
        )
        self.recommendations = self.create_recommendations(parent)
        self.player_manager = PlayerManager(
            self.settings,
            mpv_exe=mpv_exe,
            extra_args=[
                *(extra_args or []),
                "--script-opts=resume_last-auto_next=no",
                "--script=" + str(Path(__file__).resolve().parents[1] / "night_next.lua"),
            ],
            logger=self.logger,
            external_pipe=external_pipe,
        )

        initial = default_state()
        self.session = PlaybackSession(initial, vm.build_player_view(initial, {}, self.tmdb))
        self.state = ViewState(self.catalog, self.location, self.scan_state, self.session)
        self.trigger = RefreshTrigger(parent)
        self._connect_controllers(events)
        self._library_actions(events)
        self._playback_actions()
        self.trigger.requested.connect(self.now_playing.sync)

    def _connect_controllers(self, events: WindowEvents) -> None:
        self.headings = Headings(self.state, events)
        self.pages = Navigator(events, self.location)
        self.grid = LibraryGrid(
            catalog=self.catalog,
            events=events,
            headings=self.headings,
            location=self.location,
            preferences=self.preferences,
        )
        self.cards = CardPresenter(self.catalog, self.location, self.preferences)
        self.lookups = MetadataRequests(
            window=self.window,
            catalog=self.catalog,
            location=self.location,
            preferences=self.preferences,
            session=self.session,
            tmdb=self.tmdb,
        )
        self.views = CatalogPresenter(
            catalog=self.catalog,
            events=events,
            grid=self.grid,
            headings=self.headings,
            location=self.location,
            pages=self.pages,
            backlog=self.recommendations.backlog_store,
            scan_state=self.scan_state,
            tmdb=self.tmdb,
        )
        self.status_page = StatusController(
            window=self.window,
            catalog=self.catalog,
            player_manager=self.player_manager,
            scan_state=self.scan_state,
            settings=self.settings,
            tmdb=self.tmdb,
        )
        self.commands = CommandDispatcher(
            window=self.window,
            player_manager=self.player_manager,
            request_sync=self.trigger.requested,
            scan_state=self.scan_state,
            session=self.session,
        )
        self.tracks = TrackPreferences(
            catalog=self.catalog,
            events=events,
            preferences=self.preferences,
            session=self.session,
            commands=self.commands,
        )
        self.controls = PlaybackControls(
            commands=self.commands, scan_state=self.scan_state, session=self.session, tracks=self.tracks
        )
        self.titles = MediaTitles(self.window, self.player_manager, self.session)
        self.now_playing = PlayerPresenter(
            window=self.window,
            state=self.state,
            cards=self.cards,
            commands=self.commands,
            controls=self.controls,
            headings=self.headings,
            lookups=self.lookups,
            player_manager=self.player_manager,
            preferences=self.preferences,
            status_page=self.status_page,
            titles=self.titles,
            tmdb=self.tmdb,
        )

    def _library_actions(self, events: WindowEvents) -> None:
        self.scans = ScanController(
            window=self.window,
            state=self.state,
            headings=self.headings,
            library=self.library,
            lookups=self.lookups,
            now_playing=self.now_playing,
            preferences=self.preferences,
            settings=self.settings,
            status_page=self.status_page,
            tmdb=self.tmdb,
            views=self.views,
        )
        self.history_actions = HistoryController(
            window=self.window,
            cards=self.cards,
            catalog=self.catalog,
            journal=self.journal,
            preferences=self.preferences,
            scan_state=self.scan_state,
            scans=self.scans,
        )
        self.entries = EntryEditor(
            window=self.window,
            catalog=self.catalog,
            repository=self.journal.repository,
            lookups=self.lookups,
            preferences=self.preferences,
            backlog=self.recommendations.backlog_store,
            scans=self.scans,
            tmdb=self.tmdb,
        )
        self.folders = FolderController(self.catalog, self.scan_state, self.scans, self.settings)
        self.storage_actions = StorageActions(
            state=self.state,
            events=events,
            repository=self.journal.repository,
            player_manager=self.player_manager,
            preferences=self.preferences,
            scans=self.scans,
            settings=self.settings,
        )
        self.navigation = NavigationController(
            window=self.window,
            catalog=self.catalog,
            grid=self.grid,
            headings=self.headings,
            history_actions=self.history_actions,
            location=self.location,
            lookups=self.lookups,
            now_playing=self.now_playing,
            pages=self.pages,
            backlog=self.recommendations.backlog_store,
            session=self.session,
            status_page=self.status_page,
        )
        self.cleanup = CacheController(
            window=self.window,
            scan_state=self.scan_state,
            scans=self.scans,
            settings=self.settings,
            status_page=self.status_page,
            tmdb=self.tmdb,
        )

    def _playback_actions(self) -> None:
        self.styles = PlaybackStyles(self.commands, self.preferences, self.session)
        self.autoplay_actions = AutoplayController(
            window=self.window,
            catalog=self.catalog,
            commands=self.commands,
            preferences=self.preferences,
            session=self.session,
            settings=self.settings,
            tmdb=self.tmdb,
        )
        self.observer = PlaybackObserver(
            autoplay_actions=self.autoplay_actions,
            catalog=self.catalog,
            history_actions=self.history_actions,
            session=self.session,
            styles=self.styles,
            tracks=self.tracks,
        )
        self.playback = PlaybackController(
            window=self.window,
            state=self.state,
            headings=self.headings,
            now_playing=self.now_playing,
            pages=self.pages,
            player_manager=self.player_manager,
            preferences=self.preferences,
            status_page=self.status_page,
            titles=self.titles,
        )
        self.connection = PlayerConnection(self.window, self.player_manager, self.session)
        self.options = SettingsController(
            window=self.window,
            autoplay_actions=self.autoplay_actions,
            catalog=self.catalog,
            commands=self.commands,
            grid=self.grid,
            history_actions=self.history_actions,
            location=self.location,
            now_playing=self.now_playing,
            preferences=self.preferences,
            scans=self.scans,
            session=self.session,
            styles=self.styles,
            tmdb=self.tmdb,
        )
        self.loop = ApplicationLoop(
            connection=self.connection,
            lifetime=self.lifetime,
            now_playing=self.now_playing,
            observer=self.observer,
            scan_state=self.scan_state,
            scans=self.scans,
            session=self.session,
        )

    def create_recommendations(self, parent: QObject) -> Recommendations:
        return Recommendations(
            window=self.window,
            parent=parent,
            directory=self.settings["control_dir"],
            preferences=self.preferences,
            catalog=self.catalog,
            journal=self.journal,
            tmdb=self.tmdb,
        )

    def shutdown(self) -> None:
        """Close embedded playback and detach from external mpv."""
        if self.lifetime.closing:
            return
        self.lifetime.closing = True
        self.recommendations.shutdown()
        self.titles.cancel()
        try:
            self.journal.flush()
        except (OSError, sqlite3.Error):
            self.logger.exception("Cannot save session")
        self.commands.clear()
        try:
            self.loop.stop()
            self.player_manager.shutdown(terminate=False)
        except (RuntimeError, OSError, PlayerError):
            self.logger.debug("player operation failed", exc_info=True)
