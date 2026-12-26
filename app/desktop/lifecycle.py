"""Per-window startup, local diagnostics, polling and shutdown."""

import logging
import os
import threading
from dataclasses import dataclass

from PySide6.QtCore import QTimer

from desktop import CatalogState, Lifetime, PlaybackSession, ScanState
from history.controller import HistoryController
from library.scans import ScanController
from media import normalize_key
from playback.controller import AutoplayController, PlayerConnection
from playback.controls import PlaybackStyles, TrackPreferences
from playback.presentation import PlayerPresenter

@dataclass(eq=False)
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

@dataclass(eq=False)
class ApplicationLoop:
    connection: PlayerConnection
    lifetime: Lifetime
    now_playing: PlayerPresenter
    observer: PlaybackObserver
    scan_state: ScanState
    scans: ScanController
    session: PlaybackSession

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

        threading.Thread(target=self.connection.reconnect_worker, name="native-reconnect", daemon=True).start()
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

    def stop(self) -> None:
        if self.scan_state.timer is not None:
            self.scan_state.timer.stop()
        if self.timer is not None:
            self.timer.stop()

class DiagnosticFormatter(logging.Formatter):
    def formatException(self, exc_info):
        # Exception strings, source lines and absolute paths can contain private data.
        kind, _, trace = exc_info
        frames = []
        while trace:
            frames.append(f"{trace.tb_frame.f_code.co_name}:{trace.tb_lineno}")
            trace = trace.tb_next
        return f"{kind.__name__} ({' -> '.join(frames)})"

def setup_logger(control_dir: str) -> logging.Logger:
    logger = logging.getLogger("better_mpv_native")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except (OSError, ValueError):
            pass
    try:
        os.makedirs(control_dir, exist_ok=True)
        log_path = os.path.join(control_dir, "native.log")
        try:
            if os.path.isfile(log_path) and os.path.getsize(log_path) > 1024 * 1024:
                backup = log_path + ".1"
                try:
                    os.remove(backup)
                except OSError:
                    pass
                os.replace(log_path, backup)
        except OSError:
            pass
        handler = logging.FileHandler(log_path, encoding="utf-8")
        handler.setFormatter(DiagnosticFormatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
    except OSError:
        logger.addHandler(logging.NullHandler())
    return logger
