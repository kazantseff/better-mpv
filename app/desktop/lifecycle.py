"""Manage periodic updates, startup and shutdown."""

from __future__ import annotations

import logging
import sqlite3
import threading
from dataclasses import dataclass

from PySide6.QtCore import QTimer

from desktop.state import CatalogState, Lifetime, PlaybackSession, ScanState
from history.controller import HistoryController
from journal import Journal
from library.scans import ScanController
from media import normalize_key
from playback.autoplay import AutoplayController
from playback.controller import PlayerConnection
from playback.dispatch import CommandDispatcher
from playback.presentation import PlayerPresenter
from playback.titles import MediaTitles
from playback.tracks import PlaybackStyles, TrackPreferences
from player import PlayerError, PlayerManager
from recommendations import Recommendations


@dataclass(eq=False, kw_only=True)
class PlaybackObserver:
    autoplay_actions: AutoplayController
    catalog: CatalogState
    history_actions: HistoryController
    session: PlaybackSession
    styles: PlaybackStyles
    tracks: TrackPreferences

    def observe(self) -> None:
        raw = self.session.raw
        self.autoplay_actions.update()
        path = normalize_key(raw.get("path")) if raw.get("connected") and not raw.get("idle") else ""
        self.styles.observe(raw, path)
        episode_match = self.catalog.playable.get(path)
        self.history_actions.observe(raw, episode_match)
        self.tracks.observe(raw, path, episode_match["show"]["id"] if episode_match else None)


@dataclass(eq=False, kw_only=True)
class ApplicationLoop:
    commands: CommandDispatcher
    connection: PlayerConnection
    journal: Journal
    lifetime: Lifetime
    logger: logging.Logger
    now_playing: PlayerPresenter
    observer: PlaybackObserver
    player_manager: PlayerManager
    recommendations: Recommendations
    scan_state: ScanState
    scans: ScanController
    session: PlaybackSession
    titles: MediaTitles

    def __post_init__(self) -> None:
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
        self.scans.poll_folders()
        # Poll less often while stopped. Preserve the active interval
        # during startup, playback and artwork downloads.
        if self.timer is not None:
            active = self.session.raw.get("running") or self.session.busy or self.scan_state.fetching_metadata
            interval = 150 if active else 600
            if interval != self.timer.interval():
                self.timer.setInterval(interval)
        self.scans.poll_updates()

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
