"""Queue playback commands and discard obsolete file-specific actions."""

from __future__ import annotations

import logging
import threading
from collections import deque
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import SignalInstance

from desktop.events import WindowEvents
from desktop.state import Lifetime, PlaybackSession, ScanState
from i18n import tr
from player import FILE_ACTIONS, PlayerError, PlayerManager


@dataclass(eq=False, kw_only=True)
class CommandDispatcher:
    events: WindowEvents
    lifetime: Lifetime
    logger: logging.Logger
    player_manager: PlayerManager
    request_sync: SignalInstance
    scan_state: ScanState
    session: PlaybackSession

    def __post_init__(self) -> None:
        self.pending: deque[tuple[str, dict[str, Any], str | None]] = deque()
        self.active = False
        self.async_commands = False

    def enable_async_commands(self) -> None:
        """Use workers with an event loop and synchronous calls for direct clients."""
        self.async_commands = True

    def discard_obsolete_commands(self) -> None:
        if self.session.busy:
            # Drop pending commands on file changes and shutdown.
            self.pending.clear()

    def enqueue_command(self, action: str, params: dict[str, Any]) -> None:
        # Only absolute seeks and volume settings can supersede earlier values.
        if action in ("seek", "volume", "sub_delay") and self.pending and self.pending[-1][0] == action:
            self.pending.pop()
        self.pending.append((action, params, self.command_path(action)))
        self.run_next_command()

    def run_next_command(self) -> None:
        if self.active or self.lifetime.closing or not self.pending:
            return
        self.active = True
        threading.Thread(
            target=self.command_worker,
            args=self.pending.popleft(),
            name="native-player-command",
            daemon=True,
        ).start()

    def command_path(self, action: str) -> str | None:
        return (self.session.raw.get("path") or "") if action in FILE_ACTIONS else None

    def command_worker(self, action: str, params: dict[str, Any], expected_path: str | None) -> None:
        if self.lifetime.closing:
            return
        if self.session.busy:
            self.events.command_finished.emit(action, "")
            return
        error = ""
        try:
            self.player_manager.command(action, params, expected_path=expected_path)
        except Exception as exc:
            self.logger.exception("player command failed: %s", action)
            error = str(exc) or tr("Команда не выполнена")
        if not self.lifetime.closing:
            self.events.command_finished.emit(action, error)

    def on_command_finished(self, action: str, error: str) -> None:
        self.active = False
        if self.lifetime.closing or self.session.busy:
            return
        if error:
            self.events.toast.emit(error, "error")
        self.request_sync.emit()
        if error and action in ("seek", "volume"):
            self.events.sliders_reset.emit()
        if not error and action in ("seek", "seek_by", "next_episode", "audio", "subtitle"):
            self.scan_state.schedule(500 if action == "next_episode" else 900)
        self.run_next_command()

    def send(self, action: str, params: dict[str, Any] | None = None) -> None:
        if self.session.busy:
            return
        if self.async_commands:
            if not self.lifetime.closing:
                self.enqueue_command(action, params or {})
            return
        try:
            self.player_manager.command(action, params or {}, expected_path=self.command_path(action))
        except PlayerError as exc:
            self.events.toast.emit(str(exc) or tr("Команда не выполнена"), "error")
            return
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("player command failed: %s", action)
            self.events.toast.emit(str(exc) or tr("Команда не выполнена"), "error")
            return
        self.request_sync.emit()
        if action in ("seek", "seek_by", "next_episode", "audio", "subtitle"):
            self.scan_state.schedule(900 if action != "next_episode" else 500)

    def clear(self) -> None:
        self.pending.clear()

    def playback_changed(self, running: bool, had_file: bool) -> None:
        if not running:
            self.clear()
        elif had_file:
            self.pending = deque(job for job in self.pending if job[0] not in FILE_ACTIONS)
