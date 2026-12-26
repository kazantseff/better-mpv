"""Translate keyboard and QML input and serialize playback commands."""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, SignalInstance

from desktop.state import PlaybackSession, ScanState, WindowContext
from i18n import tr
from player import FILE_ACTIONS, PlayerError, PlayerManager

if TYPE_CHECKING:
    from playback.tracks import TrackPreferences


@dataclass(eq=False)
class CommandDispatcher:
    window: WindowContext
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
        if self.active or self.window.lifetime.closing or not self.pending:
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
        if self.window.lifetime.closing:
            return
        if self.session.busy:
            self.window.events.command_finished.emit(action, "")
            return
        error = ""
        try:
            self.player_manager.command(action, params, expected_path=expected_path)
        except Exception as exc:
            self.window.logger.exception("player command failed: %s", action)
            error = str(exc) or tr("Команда не выполнена")
        if not self.window.lifetime.closing:
            self.window.events.command_finished.emit(action, error)

    def on_command_finished(self, action: str, error: str) -> None:
        self.active = False
        if self.window.lifetime.closing or self.session.busy:
            return
        if error:
            self.window.events.toast.emit(error, "error")
        self.request_sync.emit()
        if error and action in ("seek", "volume"):
            self.window.events.sliders_reset.emit()
        if not error and action in ("seek", "seek_by", "next_episode", "audio", "subtitle"):
            self.scan_state.schedule(500 if action == "next_episode" else 900)
        self.run_next_command()

    def send(self, action: str, params: dict[str, Any] | None = None) -> None:
        if self.session.busy:
            return
        if self.async_commands:
            if not self.window.lifetime.closing:
                self.enqueue_command(action, params or {})
            return
        try:
            self.player_manager.command(action, params or {}, expected_path=self.command_path(action))
        except PlayerError as exc:
            self.window.events.toast.emit(str(exc) or tr("Команда не выполнена"), "error")
            return
        except Exception as exc:  # noqa: BLE001
            self.window.logger.exception("player command failed: %s", action)
            self.window.events.toast.emit(str(exc) or tr("Команда не выполнена"), "error")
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


class PlaybackControls(QObject):
    def __init__(
        self,
        *,
        commands: CommandDispatcher,
        scan_state: ScanState,
        session: PlaybackSession,
        tracks: TrackPreferences,
    ):
        super().__init__()
        self.commands = commands
        self.scan_state = scan_state
        self.session = session
        self.tracks = tracks
        self.holding = False
        self.space_down = False
        self.space_timer = QTimer(self)
        self.space_timer.setSingleShot(True)
        self.space_timer.timeout.connect(lambda: self.fast_forward(True))

    @property
    def embedded_video(self):
        return bool(
            self.session.raw.get("embedded")
            and self.session.raw.get("path")
            and not self.session.raw.get("idle")
            and self.session.raw.get("running")
        )

    def video_key(self, key: str) -> None:
        if self.embedded_video and key in {
            "F6",
            "F7",
            "F8",
            "ENTER",
            "ESC",
            "LEFT",
            "RIGHT",
            "m",
            "j",
            "v",
            "a",
            "s",
            "[",
            "]",
        }:
            self.commands.send("keypress", {"key": key})

    def set_speed(self, speed):
        if 0.5 <= speed <= 3:
            self.commands.send("speed", {"value": speed})

    def fast_forward(self, held):
        if held == self.holding:
            return
        if held and (not self.embedded_video or self.session.busy or self.session.raw.get("paused")):
            return
        self.holding = held
        self.commands.send("boost" if held else "end_boost")

    def cancel_hold(self):
        self.space_down = False
        self.space_timer.stop()
        self.fast_forward(False)

    def bind_playback_keys(self, window):
        window.installEventFilter(self)

    def eventFilter(self, source, event):
        # A Shortcut fires on press and auto-repeat. Space needs both edges.
        if event.type() == QEvent.Type.WindowDeactivate:
            self.cancel_hold()
        elif (
            event.type() in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease) and event.key() == Qt.Key.Key_Space
        ):
            if self.space_down:
                if event.type() == QEvent.Type.KeyRelease and not event.isAutoRepeat():
                    tap = self.space_timer.isActive()
                    self.cancel_hold()
                    if tap and source.property("spaceEnabled"):
                        self.toggle_pause()
                return True
            if (
                event.type() == QEvent.Type.KeyPress
                and not event.isAutoRepeat()
                and not event.modifiers()
                and source.property("spaceEnabled")
            ):
                self.space_down = True
                self.space_timer.start(350)
                return True
        return False

    def toggle_pause(self) -> None:
        self.commands.send("play_pause")

    def seek(self, position: float) -> None:
        self.commands.send("seek", {"position": float(position)})

    def seek_by(self, delta: float) -> None:
        self.commands.send("seek_by", {"delta": float(delta)})

    def set_volume(self, value: float) -> None:
        self.commands.send("volume", {"value": float(value)})

    def adjust_volume(self, delta: float) -> None:
        self.commands.send("volume_by", {"delta": delta})

    def toggle_mute(self) -> None:
        self.commands.send("mute_toggle")

    def select_audio(self, track_id: int) -> None:
        self.tracks.remember_selected("audio", track_id)
        self.commands.send("audio", {"id": int(track_id)})

    def select_subtitle(self, raw_id: str) -> None:
        text = str(raw_id)
        self.tracks.remember_selected("sub", text)
        if text in ("no", "off", "", "0"):
            self.commands.send("subtitle", {"id": "no"})
        else:
            try:
                track_id = int(text)
            except ValueError:
                return
            self.commands.send("subtitle", {"id": track_id})

    def toggle_subtitles(self) -> None:
        self.commands.send("subtitles_toggle")

    def player_action(self, command: str) -> None:
        if command in ("blur", "night", "sleep"):
            self.commands.send(command)

    def skip_accept(self) -> None:
        self.commands.send("skip_accept")

    def skip_cancel(self) -> None:
        self.commands.send("skip_cancel")

    def next_episode(self) -> None:
        self.commands.send("next_episode")
        self.scan_state.schedule(700)
