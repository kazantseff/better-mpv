"""Translate keyboard and QML input to playback commands."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt, QTimer

from desktop.state import PlaybackSession, ScanState
from playback.dispatch import CommandDispatcher
from playback.tracks import TrackPreferences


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
