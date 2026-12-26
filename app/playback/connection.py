"""Reconnect to mpv without blocking the Qt thread."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

from desktop.state import Lifetime, PlaybackSession
from player import PlayerError, PlayerManager


@dataclass(eq=False, kw_only=True)
class PlayerConnection:
    lifetime: Lifetime
    logger: logging.Logger
    player_manager: PlayerManager
    session: PlaybackSession

    def __post_init__(self) -> None:
        self.reconnect_running = False
        self.last_reconnect_probe = 0.0

    def reconnect_worker(self) -> None:
        try:
            if self.player_manager.try_reconnect():
                self.logger.info("reconnected to existing mpv")
        except Exception:  # noqa: BLE001
            self.logger.exception("reconnect failed")

    def clear_mpv_osd(self) -> None:
        """Clear a stale mpv on-screen message in the background."""
        if self.lifetime.closing:
            return
        threading.Thread(target=self.clear_osd_worker, name="native-clear-osd", daemon=True).start()

    def clear_osd_worker(self) -> None:
        try:
            self.player_manager.clear_osd()
        except (RuntimeError, OSError, PlayerError):
            self.logger.debug("player operation failed", exc_info=True)

    def probe_external_mpv(self) -> None:
        # Attach when a manually launched mpv opens the shared pipe
        # after the control center has already started.
        if self.lifetime.closing or self.reconnect_running:
            return
        if self.session.raw.get("running"):
            return
        now = time.monotonic()
        if now - self.last_reconnect_probe < 1.0:
            return
        self.last_reconnect_probe = now
        self.reconnect_running = True
        threading.Thread(target=self.probe_reconnect_once, name="native-reconnect-probe", daemon=True).start()

    def probe_reconnect_once(self) -> None:
        try:
            if not self.lifetime.closing and self.player_manager.try_reconnect():
                self.logger.info("reconnected to existing mpv")
        except (PlayerError, RuntimeError, OSError, ValueError):
            self.logger.debug("Reconnect probe failed", exc_info=True)
        finally:
            self.reconnect_running = False
