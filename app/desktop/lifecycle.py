"""Manage periodic updates, startup and shutdown."""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QTimer

from desktop.events import WindowEvents
from desktop.state import CatalogState, Lifetime, NavigationState, PlaybackSession, ScanState
from desktop.status import StatusController
from journal import Journal
from library.presentation import CatalogPresenter
from library.scans import ScanController
from personal import Preferences
from playback.controller import PlayerConnection
from playback.dispatch import CommandDispatcher
from playback.observer import PlaybackObserver
from playback.presentation import PlayerPresenter
from playback.titles import MediaTitles
from player import PlayerError, PlayerManager
from recommendations import Recommendations
from tmdb import MetadataService


@dataclass(eq=False, kw_only=True)
class ApplicationLoop:
    catalog: CatalogState
    commands: CommandDispatcher
    connection: PlayerConnection
    events: WindowEvents
    journal: Journal
    lifetime: Lifetime
    location: NavigationState
    logger: logging.Logger
    now_playing: PlayerPresenter
    observer: PlaybackObserver
    player_manager: PlayerManager
    preferences: Preferences
    recommendations: Recommendations
    scan_state: ScanState
    scans: ScanController
    session: PlaybackSession
    settings: dict[str, Any]
    status_page: StatusController
    titles: MediaTitles
    tmdb: MetadataService
    views: CatalogPresenter

    def __post_init__(self) -> None:
        self.last_scan = time.monotonic()
        self.started = False
        self.timer: QTimer | None = None

    def initialize(self) -> None:
        if self.started:
            return
        self.started = True

        self.scan_state.timer = QTimer()
        self.scan_state.timer.setSingleShot(True)
        self.scan_state.timer.timeout.connect(self.scans.scheduled_reload)

        self.scans.reload(force_scan=True, initial=True)

        self.timer = QTimer()
        self.timer.setInterval(150)
        self.timer.timeout.connect(self.tick)
        self.timer.start()

        threading.Thread(
            target=self.connection.reconnect_worker, name="native-reconnect", daemon=True
        ).start()
        self.now_playing.sync()

    def tick(self) -> None:
        if self.lifetime.closing:
            return
        self.now_playing.sync()
        self.connection.probe_external_mpv()
        self.observer.observe()
        if (
            self.scan_state.asynchronous
            and self.preferences.features["autoScan"]
            and not self.scan_state.active
            and self.settings["library_roots"]
            and time.monotonic() - self.last_scan >= 30
        ):
            self.last_scan = time.monotonic()
            self.scans.request_scan("folders")
        # Poll less often while stopped. Preserve the active interval
        # during startup, playback and artwork downloads.
        if self.timer is not None:
            active = self.session.raw.get("running") or self.session.busy or self.scan_state.fetching_metadata
            interval = 150 if active else 600
            if interval != self.timer.interval():
                self.timer.setInterval(interval)
        # Background title and artwork updates
        current_generation = self.tmdb.generation
        fetching_now = self.tmdb.is_fetching()
        changed = False
        if current_generation != self.scan_state.metadata_generation:
            self.scan_state.metadata_generation = current_generation
            changed = True
        if fetching_now != self.scan_state.fetching_metadata:
            self.scan_state.fetching_metadata = fetching_now
            self.events.meta_changed.emit()
            changed = True
        if changed and self.catalog.snapshot is not None:
            self.views.rebuild()
            self.now_playing.refresh()
            if self.location.page == "status":
                self.status_page.refresh()
        # mpv writes watch_progress.json every two seconds.
        mtime = self.scans.file_mtime()
        if mtime != self.scan_state.progress_mtime:
            self.scan_state.progress_mtime = mtime
            self.scan_state.schedule(120)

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
        if self.scan_state.timer is not None:
            self.scan_state.timer.stop()
        try:
            if self.timer is not None:
                self.timer.stop()
            self.player_manager.shutdown(terminate=False)
        except (RuntimeError, OSError, PlayerError):
            self.logger.debug("player operation failed", exc_info=True)
