"""Dispatch playback commands, handle keyboard input and restore tracks and styles."""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal, SignalInstance

from desktop import CatalogState, PlaybackSession, ScanState, WindowContext, WindowEvents
from i18n import tr
from media import normalize_key
from personal import Preferences
from playback import PlayerState
from playback.commands import boost_speed
from playback.picture import SHADERS
from player import FILE_ACTIONS, SUB_DEFAULTS, PlayerError, PlayerManager

@dataclass(eq=False)
class CommandDispatcher:
    window: WindowContext
    player_manager: PlayerManager
    request_sync: SignalInstance
    scan_state: ScanState
    session: PlaybackSession
    preferences: Preferences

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
        threading.Thread(target=self.command_worker, args=self.pending.popleft(), name="native-player-command",
                         daemon=True).start()

    def command_path(self, action: str) -> str | None:
        return (self.session.raw.get("path") or "") if action in FILE_ACTIONS else None

    def _execute(self, action: str, params: dict[str, Any], expected_path: str | None) -> None:
        result = self.player_manager.command(action, params, expected_path=expected_path)
        # Only a successful volume control can replace the last choice. Idle and
        # incomplete snapshots can display a default volume during startup.
        if action in ("volume", "volume_by") and result and result.get("volume_known"):
            self.preferences.remember_volume(result["volume"])
        # A load can finish between the command and its readback. Never attribute
        # the next file's defaults to the episode where the user clicked.
        if (action in ("shader", "deband") and not params.get("restore") and result and expected_path
                and normalize_key(result.get("path")) == normalize_key(expected_path)
                and (action != "shader" or result.get("shader") == params.get("name"))):
            self.window.events.picture_applied.emit(action, result)

    def command_worker(self, action: str, params: dict[str, Any], expected_path: str | None) -> None:
        if self.window.lifetime.closing:
            return
        if self.session.busy:
            self.window.events.command_finished.emit(action, "")
            return
        error = ""
        try:
            self._execute(action, params, expected_path)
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
        if not error:
            self._schedule_scan(action)
        self.run_next_command()

    def _schedule_scan(self, action: str) -> None:
        if action in ("seek", "seek_by", "next_episode", "audio", "subtitle"):
            self.scan_state.schedule(500 if action == "next_episode" else 900)

    def send(self, action: str, params: dict[str, Any] | None = None) -> None:
        if self.session.busy:
            return
        if self.async_commands:
            if not self.window.lifetime.closing:
                self.enqueue_command(action, params or {})
            return
        try:
            self._execute(action, params or {}, self.command_path(action))
        except Exception as exc:
            if not isinstance(exc, PlayerError):
                self.window.logger.exception("player command failed: %s", action)
            self.window.events.toast.emit(str(exc) or tr("Команда не выполнена"), "error")
            return
        self.request_sync.emit()
        self._schedule_scan(action)

    def clear(self) -> None:
        self.pending.clear()

    def playback_changed(self, running: bool, had_file: bool) -> None:
        if not running:
            self.clear()
        elif had_file:
            self.pending = deque(job for job in self.pending if job[0] not in FILE_ACTIONS)

VIDEO_KEYS = frozenset("F6 F7 F8 ENTER ESC LEFT RIGHT m j v a s [ ]".split())

class PlaybackControls(QObject):
    boost_changed = Signal()

    def __init__(self, *, commands: CommandDispatcher, scan_state: ScanState, session: PlaybackSession,
                 tracks: TrackPreferences):
        super().__init__()
        self.commands = commands
        self.scan_state = scan_state
        self.session = session
        self.tracks = tracks
        self.boost_rate = 0
        self.space_down = False
        self.space_timer = QTimer(self)
        self.space_timer.setSingleShot(True)
        self.space_timer.timeout.connect(lambda: self.fast_forward(True))

    @property
    def embedded_video(self):
        raw = self.session.raw
        return bool(raw.get("embedded") and raw.get("path") and not raw.get("idle") and raw.get("running"))

    def video_key(self, key: str) -> None:
        raw = self.session.raw
        connected_seek = key in ("LEFT", "RIGHT") and raw.get("connected") and raw.get("path") and not raw.get("idle")
        if key in VIDEO_KEYS and (self.embedded_video or connected_seek):
            self.commands.send("keypress", {"key": key})

    def set_shader(self, name: str) -> None:
        self.commands.send("shader", {"name": name})

    def set_speed(self, speed):
        if 0.5 <= speed <= 3:
            self.commands.send("speed", {"value": speed})

    def fast_forward(self, held):
        if held == bool(self.boost_rate):
            return
        if held and (not self.embedded_video or self.session.busy or self.session.raw.get("paused")):
            return
        # Capture once so the boosted speed reported by mpv cannot advance the badge again.
        self.boost_rate = boost_speed(self.session.raw.get("speed", 1)) if held else 0
        self.boost_changed.emit()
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
        elif (event.type() in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease) and event.key() == Qt.Key.Key_Space):
            if self.space_down:
                if event.type() == QEvent.Type.KeyRelease and not event.isAutoRepeat():
                    tap = self.space_timer.isActive()
                    self.cancel_hold()
                    if tap and source.property("spaceEnabled"):
                        self.commands.send("play_pause")
                return True
            if (event.type() == QEvent.Type.KeyPress and not event.isAutoRepeat() and not event.modifiers()
                    and source.property("spaceEnabled")):
                self.space_down = True
                self.space_timer.start(350)
                return True
        return False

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

    def player_action(self, command: str) -> None:
        if command in ("blur", "night", "sleep"):
            self.commands.send(command)

    def next_episode(self) -> None:
        self.commands.send("next_episode")
        self.scan_state.schedule(700)

@dataclass(eq=False)
class TrackPreferences:
    catalog: CatalogState
    events: WindowEvents
    preferences: Preferences
    session: PlaybackSession

    commands: CommandDispatcher

    def __post_init__(self) -> None:
        self.previous_tracks: dict[str, Any] = {}
        self.restoring: dict[str, Any] = {}

    def observe(self, raw: PlayerState, path: str, key: str | None) -> None:
        if key is None or self.session.busy or not self.preferences.features["tracks"]:
            self.session.track_path = ""
            return
        if not raw.get("tracks"):
            return
        name = "tracks/" + key
        saved = self.preferences.options.get(name, {})
        current = {kind: preference(raw, kind) for kind in ("audio", "sub")}
        current["visibility"] = raw["sub_visibility"]
        if path != self.session.track_path:
            self.session.track_path = path
            self.previous_tracks = current
            self.restoring.clear()
            for kind in ("audio", "sub"):
                if kind in saved:
                    choice = match_track(raw["tracks"], kind, saved[kind])
                    if choice is not None and choice != (current[kind] or {}).get("id"):
                        self.restoring[kind] = choice
                        self.commands.send("audio" if kind == "audio" else "subtitle", {"id": choice})
            if "visibility" in saved and saved["visibility"] != current["visibility"]:
                self.commands.send("visibility", {"visible": saved["visibility"]})
        else:
            changes = {
                track_kind: selected_track
                for track_kind, selected_track in current.items()
                if selected_track is not None and selected_track != self.previous_tracks[track_kind]
            }
            for kind in ("audio", "sub"):
                if kind in changes and self.restoring.pop(kind, None) == changes[kind]["id"]:
                    del changes[kind]
            if changes:
                self.preferences.save(name, {**saved, **changes})
            self.previous_tracks = current

    def remember_selected(self, kind, value):
        # A click on a track already active in mpv produces no state change.
        raw = self.session.raw
        episode_match = self.catalog.playable.get(normalize_key(raw.get("path")))
        saved_track = preference(raw, kind)
        if (self.preferences.features["tracks"] and episode_match and saved_track
                and str(saved_track["id"]) == str(value)):
            name = "tracks/" + episode_match["show"]["id"]
            self.preferences.save(name, {**self.preferences.options.get(name, {}), kind: saved_track})

    def forget_tracks(self, key):
        if key and self.preferences.save("tracks/" + key, {}):
            self.events.toast.emit(tr("Выбор дорожек сброшен для следующих серий"), "success")

def track_key(track):
    return [str(track.get(field_name) or "").strip().casefold() for field_name in ("lang", "title", "codec")
            ] + [bool(track.get("forced")), bool(track.get("external"))]

def preference(raw, kind):
    selected = raw.get("aid" if kind == "audio" else "sid")
    if kind == "sub" and selected in ("no", False, None):
        return {"id": "no"}
    for track in raw.get("tracks", []):
        if track["type"] == kind and track["id"] == selected:
            return {"id": selected, "key": track_key(track)}

def match_track(tracks, kind, saved_track):
    if saved_track.get("id") == "no":
        return "no"
    key = saved_track["key"]
    candidates = [track for track in tracks if track["type"] == kind]
    exact = [track for track in candidates if track_key(track) == key]
    if exact:
        return next((track["id"] for track in exact if track["id"] == saved_track["id"]), exact[0]["id"])
    # Avoid silently switching dubs when more than one has the same language.
    for field in (1, 0):
        hits = [
            track for track in candidates
            if key[field] and track_key(track)[field] == key[field] and track_key(track)[3] == key[3]
        ]
        if len(hits) == 1:
            return hits[0]["id"]

@dataclass(eq=False)
class PlaybackStyles:
    commands: CommandDispatcher
    preferences: Preferences
    session: PlaybackSession

    def observe(self, raw: PlayerState, path: str) -> None:
        self.sync_levels(raw)
        self.restore_picture(raw, path)
        if not self.session.busy and path != self.session.style_path:
            self.session.style_path = path
            if path and self.preferences.features["custom"]:
                self.commands.send("sub_style", {"style": self.subtitle_style})

    def picture_key(self, path: str) -> str:
        match = self.preferences.catalog.playable.get(path)
        if match and match["show"]["kind"] == "anime":
            return "picture/" + match["show"]["id"]
        return ""

    def remember_picture(self, action: str, state: dict) -> None:
        key = self.picture_key(normalize_key(state.get("path")))
        if not key or not state.get("pictureSupported"):
            return
        saved = self.preferences.options.get(key)
        previous = saved if isinstance(saved, dict) else {}
        if previous.get(action) != state[action]:
            self.preferences.save(key, {**previous, action: state[action]})

    def restore_picture(self, raw: PlayerState, path: str) -> None:
        if self.session.busy:
            return
        key = self.picture_key(path)
        if not key:
            self.session.picture_file = None
            return
        signature = (key, path, raw.get("pid"))
        if self.session.picture_file == signature or not raw.get("pictureSupported"):
            return
        self.session.picture_file = signature
        saved = self.preferences.options.get(key)
        if not isinstance(saved, dict):
            return
        # Set the inexpensive option before the first shader compilation can stall mpv.
        deband = saved.get("deband")
        if isinstance(deband, bool) and deband != raw["deband"]:
            self.commands.send("deband", {"enabled": deband, "restore": True})
        shader = saved.get("shader")
        if isinstance(shader, str) and (shader == "off" or shader in SHADERS) and shader != raw["shader"]:
            self.commands.send("shader", {"name": shader, "restore": True})

    def apply_style(self):
        if self.session.raw.get("path") and not self.session.busy:
            self.commands.send("sub_style",
                               {"style": self.subtitle_style if self.preferences.features["custom"] else {}})

    def sync_levels(self, raw):
        if self.session.busy or not raw.get("connected") or raw.get("idle"):
            self.session.level_path = ""
            return
        desired = self.preferences.features["levels"] and not raw.get("af_night")
        if desired and not any(track["type"] == "audio" for track in raw.get("tracks", [])):
            return
        signature = (raw["path"], desired, raw.get("pid"))
        if signature != self.session.level_path:
            self.session.level_path = signature
            if desired != bool(raw.get("levels")):
                self.commands.send("levels", {"enabled": desired})

    @property
    def subtitle_style(self):
        return self.preferences.options.get("sub_style") or SUB_DEFAULTS

    def subtitle_delay(self, delay):
        if -30 <= delay <= 30:
            self.commands.send("sub_delay", {"delay": round(delay, 2)})
