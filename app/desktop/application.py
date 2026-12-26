"""Compose window services once. Each controller receives only its declared dependencies."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from PySide6.QtCore import QObject

import viewmodel as vm
from config import load_settings
from desktop.cleanup import CacheController
from desktop.events import RefreshTrigger, WindowEvents
from desktop.headings import Headings
from desktop.lifecycle import ApplicationLoop
from desktop.navigation import NavigationController
from desktop.options import SettingsController
from desktop.pages import Navigator
from desktop.state import CatalogState, Lifetime, NavigationState, PlaybackSession, ScanState
from desktop.status import StatusController
from diagnostics import setup_logger
from history.controller import HistoryController
from journal import Journal
from library.actions import StorageActions
from library.cards import CardPresenter
from library.entries import EntryEditor
from library.folders import FolderController
from library.grid import LibraryGrid
from library.presentation import CatalogPresenter
from library.rows import LibraryRows
from library.scans import ScanController
from media import MediaLibrary
from metadata.requests import MetadataRequests
from personal import Preferences
from playback.autoplay import AutoplayController
from playback.connection import PlayerConnection
from playback.controller import PlaybackController
from playback.controls import PlaybackControls
from playback.dispatch import CommandDispatcher
from playback.observer import PlaybackObserver
from playback.presentation import PlayerPresenter
from playback.styles import PlaybackStyles
from playback.titles import MediaTitles
from playback.tracks import TrackPreferences
from player import PlayerManager, default_state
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
        self.preferences = Preferences(
            catalog=self.catalog, events=events, journal=self.journal, settings=self.settings
        )
        self.location = NavigationState(
            "continue" if self.preferences.features["continuePage"] else "library"
        )
        self.tmdb = MetadataService(self.settings)
        self.calendar = ReleaseCalendar(
            parent=parent,
            location=self.location,
            catalog=self.catalog,
            tmdb=self.tmdb,
            preferences=self.preferences,
            journal=self.journal,
            events=events,
            logger=self.logger,
            lifetime=self.lifetime,
        )
        self.events = events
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
        self.trigger = RefreshTrigger(parent)
        self._connect_controllers(events)
        self._library_actions(events)
        self._playback_actions(events)
        self.trigger.requested.connect(self.now_playing.sync)

    def _connect_controllers(self, events: WindowEvents) -> None:
        self.headings = Headings(
            catalog=self.catalog,
            events=events,
            location=self.location,
            scan_state=self.scan_state,
            session=self.session,
        )
        self.pages = Navigator(events=events, location=self.location)
        self.grid = LibraryGrid(
            catalog=self.catalog,
            events=events,
            headings=self.headings,
            journal=self.journal,
            location=self.location,
            preferences=self.preferences,
        )
        self.cards = CardPresenter(catalog=self.catalog, location=self.location, preferences=self.preferences)
        self.lookups = MetadataRequests(
            catalog=self.catalog,
            events=events,
            lifetime=self.lifetime,
            location=self.location,
            logger=self.logger,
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
            recommendations=self.recommendations,
            scan_state=self.scan_state,
            tmdb=self.tmdb,
        )
        self.status_page = StatusController(
            catalog=self.catalog,
            events=events,
            lifetime=self.lifetime,
            logger=self.logger,
            player_manager=self.player_manager,
            scan_state=self.scan_state,
            settings=self.settings,
            tmdb=self.tmdb,
        )
        self.commands = CommandDispatcher(
            events=events,
            lifetime=self.lifetime,
            logger=self.logger,
            player_manager=self.player_manager,
            request_sync=self.trigger.requested,
            scan_state=self.scan_state,
            session=self.session,
        )
        self.tracks = TrackPreferences(
            catalog=self.catalog,
            events=events,
            journal=self.journal,
            preferences=self.preferences,
            session=self.session,
        )
        self.controls = PlaybackControls(
            commands=self.commands, scan_state=self.scan_state, session=self.session, tracks=self.tracks
        )
        self.titles = MediaTitles(
            lifetime=self.lifetime,
            logger=self.logger,
            player_manager=self.player_manager,
            session=self.session,
        )
        self.now_playing = PlayerPresenter(
            cards=self.cards,
            catalog=self.catalog,
            commands=self.commands,
            controls=self.controls,
            events=events,
            headings=self.headings,
            location=self.location,
            logger=self.logger,
            lookups=self.lookups,
            player_manager=self.player_manager,
            preferences=self.preferences,
            scan_state=self.scan_state,
            session=self.session,
            status_page=self.status_page,
            titles=self.titles,
            tmdb=self.tmdb,
        )

    def _library_actions(self, events: WindowEvents) -> None:
        self.scans = ScanController(
            catalog=self.catalog,
            events=events,
            headings=self.headings,
            library=self.library,
            lifetime=self.lifetime,
            location=self.location,
            logger=self.logger,
            lookups=self.lookups,
            now_playing=self.now_playing,
            preferences=self.preferences,
            scan_state=self.scan_state,
            session=self.session,
            settings=self.settings,
            status_page=self.status_page,
            tmdb=self.tmdb,
            views=self.views,
        )
        self.history_actions = HistoryController(
            cards=self.cards,
            catalog=self.catalog,
            events=events,
            journal=self.journal,
            lifetime=self.lifetime,
            logger=self.logger,
            preferences=self.preferences,
            scan_state=self.scan_state,
            scans=self.scans,
        )
        self.entries = EntryEditor(
            catalog=self.catalog,
            events=events,
            repository=self.journal.repository,
            logger=self.logger,
            lookups=self.lookups,
            preferences=self.preferences,
            recommendations=self.recommendations,
            scans=self.scans,
            tmdb=self.tmdb,
        )
        self.folders = FolderController(
            catalog=self.catalog, scan_state=self.scan_state, scans=self.scans, settings=self.settings
        )
        self.storage_actions = StorageActions(
            catalog=self.catalog,
            events=events,
            repository=self.journal.repository,
            location=self.location,
            player_manager=self.player_manager,
            preferences=self.preferences,
            scan_state=self.scan_state,
            scans=self.scans,
            session=self.session,
            settings=self.settings,
        )
        self.navigation = NavigationController(
            catalog=self.catalog,
            events=events,
            grid=self.grid,
            headings=self.headings,
            history_actions=self.history_actions,
            journal=self.journal,
            location=self.location,
            logger=self.logger,
            lookups=self.lookups,
            now_playing=self.now_playing,
            pages=self.pages,
            recommendations=self.recommendations,
            session=self.session,
            status_page=self.status_page,
        )
        self.cleanup = CacheController(
            events=events,
            lifetime=self.lifetime,
            logger=self.logger,
            now_playing=self.now_playing,
            scan_state=self.scan_state,
            scans=self.scans,
            settings=self.settings,
            status_page=self.status_page,
            tmdb=self.tmdb,
            views=self.views,
        )

    def _playback_actions(self, events: WindowEvents) -> None:
        self.styles = PlaybackStyles(
            commands=self.commands, journal=self.journal, preferences=self.preferences, session=self.session
        )
        self.autoplay_actions = AutoplayController(
            events=events,
            catalog=self.catalog,
            commands=self.commands,
            journal=self.journal,
            logger=self.logger,
            preferences=self.preferences,
            session=self.session,
            settings=self.settings,
            tmdb=self.tmdb,
        )
        self.observer = PlaybackObserver(
            autoplay_actions=self.autoplay_actions,
            catalog=self.catalog,
            commands=self.commands,
            events=events,
            history_actions=self.history_actions,
            journal=self.journal,
            logger=self.logger,
            preferences=self.preferences,
            scan_state=self.scan_state,
            session=self.session,
            styles=self.styles,
        )
        self.playback = PlaybackController(
            catalog=self.catalog,
            events=events,
            headings=self.headings,
            lifetime=self.lifetime,
            location=self.location,
            logger=self.logger,
            now_playing=self.now_playing,
            pages=self.pages,
            player_manager=self.player_manager,
            preferences=self.preferences,
            scan_state=self.scan_state,
            session=self.session,
            status_page=self.status_page,
            titles=self.titles,
        )
        self.connection = PlayerConnection(
            lifetime=self.lifetime,
            logger=self.logger,
            player_manager=self.player_manager,
            session=self.session,
        )
        self.options = SettingsController(
            autoplay_actions=self.autoplay_actions,
            catalog=self.catalog,
            commands=self.commands,
            events=events,
            grid=self.grid,
            headings=self.headings,
            history_actions=self.history_actions,
            journal=self.journal,
            location=self.location,
            logger=self.logger,
            now_playing=self.now_playing,
            preferences=self.preferences,
            scan_state=self.scan_state,
            scans=self.scans,
            session=self.session,
            settings=self.settings,
            status_page=self.status_page,
            styles=self.styles,
            tmdb=self.tmdb,
            views=self.views,
        )
        self.loop = ApplicationLoop(
            catalog=self.catalog,
            commands=self.commands,
            connection=self.connection,
            events=events,
            journal=self.journal,
            lifetime=self.lifetime,
            location=self.location,
            logger=self.logger,
            now_playing=self.now_playing,
            observer=self.observer,
            player_manager=self.player_manager,
            preferences=self.preferences,
            recommendations=self.recommendations,
            scan_state=self.scan_state,
            scans=self.scans,
            session=self.session,
            settings=self.settings,
            status_page=self.status_page,
            titles=self.titles,
            tmdb=self.tmdb,
            views=self.views,
        )

    def create_recommendations(self, parent: QObject) -> Recommendations:
        return Recommendations(
            parent=parent,
            directory=self.settings["control_dir"],
            preferences=self.preferences,
            catalog=self.catalog,
            lifetime=self.lifetime,
            events=self.events,
            journal=self.journal,
            logger=self.logger,
            tmdb=self.tmdb,
        )
