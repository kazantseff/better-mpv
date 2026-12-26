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
        settings = self.settings = load_settings(config_path, state_path)
        self.logger = logger or setup_logger(settings["control_dir"])
        journal = self.journal = Journal(settings["control_dir"], settings.get("watch_time_file"), settings)
        self.library = MediaLibrary(settings)
        self.library.repository = journal.repository
        window = self.window = WindowContext(events, self.logger, Lifetime())
        scan = self.scan_state = ScanState(window.lifetime)
        catalog = self.catalog = CatalogState(settings, LibraryRows(parent))
        prefs = self.preferences = Preferences(catalog, events, journal, settings)
        location = self.location = NavigationState(
            "continue" if prefs.features["continuePage"] else "library"
        )
        # Metadata and playback read the saved language and feature flags at startup.
        tmdb = self.tmdb = MetadataService(settings)
        player = self.player_manager = PlayerManager(
            settings,
            mpv_exe=mpv_exe,
            logger=self.logger,
            external_pipe=external_pipe,
            extra_args=[
                *(extra_args or []),
                "--script-opts=resume_last-auto_next=no",
                "--script=" + str(Path(__file__).resolve().parents[1] / "night_next.lua"),
            ],
        )

        initial = default_state()
        session = self.session = PlaybackSession(initial, vm.build_player_view(initial, {}, tmdb))
        state = ViewState(catalog, location, scan, session)

        self.calendar = ReleaseCalendar(
            window=window, parent=parent, location=location, catalog=catalog, tmdb=tmdb, preferences=prefs
        )
        self.recommendations = self.create_recommendations(parent)
        backlog = self.recommendations.backlog_store
        headings = Headings(state, events)
        pages = self.pages = Navigator(events, location)
        grid = self.grid = LibraryGrid(catalog, events, headings, location, prefs)
        cards = self.cards = CardPresenter(catalog, location, prefs)
        lookups = self.lookups = MetadataRequests(state, window, prefs, tmdb)
        self.views = CatalogPresenter(state, events, grid, headings, pages, backlog, tmdb)
        status = self.status_page = StatusController(window, catalog, player, scan, settings, tmdb)

        self.trigger = RefreshTrigger(parent)
        commands = self.commands = CommandDispatcher(window, player, self.trigger.requested, scan, session)
        tracks = self.tracks = TrackPreferences(catalog, events, prefs, session, commands)
        controls = self.controls = PlaybackControls(
            commands=commands, scan_state=scan, session=session, tracks=tracks
        )
        titles = self.titles = MediaTitles(window, player, session)
        playing = self.now_playing = PlayerPresenter(
            window, state, cards, commands, controls, headings, lookups, player, prefs, status, titles, tmdb
        )
        self.trigger.requested.connect(playing.sync)
        self.playback = PlaybackController(
            window, state, headings, playing, pages, player, prefs, status, titles
        )

        scans = self.scans = ScanController(
            window, state, headings, self.library, lookups, playing, prefs, settings, status, tmdb, self.views
        )
        history = self.history_actions = HistoryController(
            window, cards, catalog, journal, prefs, scan, scans
        )
        self.entries = EntryEditor(window, catalog, journal.repository, lookups, prefs, backlog, scans, tmdb)
        self.folders = FolderController(catalog, scan, scans, settings)
        self.storage_actions = StorageActions(
            state, events, journal.repository, player, prefs, scans, settings
        )
        self.navigation = NavigationController(
            state, window, grid, headings, history, lookups, playing, pages, backlog, status
        )
        self.cleanup = CacheController(window, scan, scans, settings, status, tmdb)

        styles = self.styles = PlaybackStyles(commands, prefs, session)
        autoplay = self.autoplay_actions = AutoplayController(
            window, catalog, commands, prefs, session, settings, tmdb
        )
        self.options = SettingsController(
            state, window, autoplay, commands, grid, history, playing, prefs, scans, styles, tmdb
        )
        self.observer = PlaybackObserver(autoplay, catalog, history, session, styles, tracks)
        self.connection = PlayerConnection(window, player, session)
        self.loop = ApplicationLoop(
            self.connection, window.lifetime, playing, self.observer, scan, scans, session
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
        if self.window.lifetime.closing:
            return
        self.window.lifetime.closing = True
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
