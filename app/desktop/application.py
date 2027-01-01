"""Compose window services once. Each controller receives only its declared dependencies."""

import logging
import os
import sqlite3
from pathlib import Path

from PySide6.QtCore import QObject

import desktop
import viewmodel as vm
from config import default_config_dir, default_state_dir, load_settings
from desktop.lifecycle import ApplicationLoop, PlaybackObserver, setup_logger
from desktop.navigation import NavigationController
from desktop.status import CacheController, StatusController
from history.controller import HistoryController
from journal import Journal
from library.imports import TitleImport
from library.presentation import CatalogPresenter, LibraryRows
from library.scans import ScanController
from library.storage import EntryEditor, FolderController, StorageActions
from media import MediaLibrary
from metadata.requests import ReleaseCalendar
from personal import Preferences, SettingsController
from playback.controller import AutoplayController, PlaybackController, PlayerConnection
from playback.controls import CommandDispatcher, PlaybackControls, PlaybackStyles, TrackPreferences
from playback.presentation import MediaTitles, PlayerPresenter
from player import PlayerError, PlayerManager, default_state
from recommendations import Recommendations
from tmdb import MetadataService

class Desktop:
    def __init__(self, *, parent: QObject, events: desktop.WindowEvents, config_dir: str | None, state_dir: str | None,
                 mpv_exe: str | None, extra_args: list[str] | None, logger: logging.Logger | None,
                 external_pipe: str | None):
        config_path = os.path.abspath(config_dir) if config_dir else str(default_config_dir())
        state_path = os.path.abspath(state_dir) if state_dir else str(default_state_dir())
        settings = self.settings = load_settings(config_path, state_path)
        self.logger = logger or setup_logger(settings["control_dir"])
        journal = self.journal = Journal(settings["control_dir"], settings.get("watch_time_file"), settings)
        self.library = MediaLibrary(settings)
        self.library.repository = journal.repository
        window = self.window = desktop.WindowContext(events, self.logger, desktop.Lifetime())
        scan = self.scan_state = desktop.ScanState(window.lifetime)
        catalog = self.catalog = desktop.CatalogState(settings, LibraryRows(parent))
        prefs = self.preferences = Preferences(catalog, events, journal, settings)
        location = self.location = desktop.NavigationState("continue" if prefs.features["continuePage"] else "library")
        # Metadata and playback read the saved language and feature flags at startup.
        tmdb = self.tmdb = MetadataService(settings)
        player = self.player_manager = PlayerManager(
            settings, mpv_exe=mpv_exe, logger=self.logger, external_pipe=external_pipe, extra_args=[
                *(extra_args or []), "--script-opts=resume_last-auto_next=no",
                "--script=" + str(Path(__file__).resolve().parents[1] / "night_next.lua")
            ])

        initial = default_state()
        session = self.session = desktop.PlaybackSession(initial, vm.build_player_view(initial, {}, tmdb))
        state = desktop.ViewState(catalog, location, scan, session)

        self.calendar = ReleaseCalendar(window=window, parent=parent, location=location, catalog=catalog, tmdb=tmdb,
                                        preferences=prefs)
        self.recommendations = self.create_recommendations(parent)
        backlog = self.recommendations.backlog_store
        views = self.views = CatalogPresenter(state, window, prefs, backlog, tmdb)
        status = self.status_page = StatusController(window, catalog, player, scan, tmdb)

        self.trigger = desktop.RefreshTrigger(parent)
        commands = self.commands = CommandDispatcher(window, player, self.trigger.requested, scan, session, prefs)
        tracks = self.tracks = TrackPreferences(catalog, events, prefs, session, commands)
        controls = self.controls = PlaybackControls(commands=commands, scan_state=scan, session=session, tracks=tracks)
        titles = self.titles = MediaTitles(window, player, session)
        playing = self.now_playing = PlayerPresenter(state, window, views, controls, player, status, titles)
        self.trigger.requested.connect(playing.sync)
        scans = self.scans = ScanController(state, window, views, self.library, playing, status, tmdb)
        history = self.history_actions = HistoryController(window, views.cards, catalog, journal, prefs, scan, scans)
        self.playback = PlaybackController(state, window, views, playing, player, status, history)
        self.entries = EntryEditor(window, catalog, journal.repository, views.lookups, prefs, backlog, scans, tmdb)
        self.folders = FolderController(catalog, scan, scans)
        self.title_import = TitleImport(parent, window, self.folders)
        self.storage_actions = StorageActions(state, events, journal.repository, player, prefs, scans)
        self.navigation = NavigationController(state, window, views, history, playing, status)
        self.cleanup = CacheController(window, scan, scans, settings, status, tmdb)

        styles = self.styles = PlaybackStyles(commands, prefs, session)
        autoplay = self.autoplay_actions = AutoplayController(window, catalog, commands, prefs, session, tmdb)
        self.options = SettingsController(state, window, views, autoplay_actions=autoplay, history_actions=history,
                                          now_playing=playing, preferences=prefs, scans=scans, styles=styles,
                                          commands=commands)
        self.observer = PlaybackObserver(autoplay, catalog, history, session, styles, tracks)
        self.connection = PlayerConnection(window, player, session)
        self.loop = ApplicationLoop(self.connection, window.lifetime, playing, self.observer, scan, scans, session)

    def create_recommendations(self, parent: QObject) -> Recommendations:
        return Recommendations(window=self.window, parent=parent, directory=self.settings["control_dir"],
                               preferences=self.preferences, catalog=self.catalog, journal=self.journal, tmdb=self.tmdb)

    def shutdown(self) -> None:
        """Close embedded playback and detach from external mpv."""
        if self.window.lifetime.closing:
            return
        self.window.lifetime.closing = True
        self.recommendations.shutdown()
        self.tmdb.allow_downloads(False)
        self.tmdb.cache.flush()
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
