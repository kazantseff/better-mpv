"""Qt playback commands, shortcuts, asynchronous delivery and player snapshots."""

from __future__ import annotations

import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    Property,
    QEvent,
    QObject,
    Qt,
    QTimer,
    Signal,
    Slot,
)

import viewmodel as vm
from i18n import tr
from library.progress import resume_position
from media import (
    end_threshold,
    normalize_key,
)
from personal import PersonalBridge
from player import FILE_ACTIONS, PlayerError, PlayerManager, default_state


class PlaybackController(PersonalBridge):
    playerChanged = Signal()
    playFinished = Signal(bool, str)
    quitFinished = Signal()
    _commandFinished = Signal(str, str)
    playerPanelChanged = Signal()
    slidersReset = Signal()

    def _init_playback(self, mpv_exe, extra_args, external_pipe):
        self._holding = False
        self._space_down = False
        self._space_timer = QTimer(self)
        self._space_timer.setSingleShot(True)
        self._space_timer.timeout.connect(lambda: self.fastForward(True))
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
        self._player_raw: dict[str, Any] = default_state()
        self._player_view: dict[str, Any] = vm.build_player_view(self._player_raw, {}, self.tmdb)
        self._rating_player_key = ""
        self._media_title_lock = threading.Lock()
        self._media_title_apply_lock = threading.Lock()
        self._media_title_seq = 0
        self._media_title_sent: tuple[str, str] | None = None
        self._media_title_pending: tuple[str, str] | None = None

        self._player_busy = False
        self._player_busy_text = ""
        self._reconnect_running = False
        self._last_reconnect_probe = 0.0

        self.playFinished.connect(self._on_play_finished)
        self.quitFinished.connect(self._on_quit_finished)
        self._commandFinished.connect(self._on_command_finished)
        self._pending_commands: deque[tuple[str, dict[str, Any], str | None]] = deque()
        self._command_active = False
        self._quit_failed = False
        self._async_commands = False
        self._panel_source = self._player_view
        self.playerChanged.connect(self._notify_panel)
        self.busyChanged.connect(self._discard_obsolete_commands)

    def _reconnect_worker(self) -> None:
        try:
            if self.player_manager.try_reconnect():
                self.logger.info("reconnected to existing mpv")
        except Exception:  # noqa: BLE001
            self.logger.exception("reconnect failed")

    @Slot()
    def clearMpvOsd(self) -> None:
        """Clear a stale mpv on-screen message in the background."""
        if self._closing:
            return
        threading.Thread(target=self._clear_osd_worker, name="native-clear-osd", daemon=True).start()

    def _clear_osd_worker(self) -> None:
        try:
            self.player_manager.clear_osd()
        except (RuntimeError, OSError, PlayerError):
            self.logger.debug("player operation failed", exc_info=True)

    def _probe_external_mpv(self) -> None:
        # Attach when a manually launched mpv opens the shared pipe
        # after the control center has already started.
        if self._closing or self._reconnect_running:
            return
        if self._player_raw.get("running"):
            return
        now = time.monotonic()
        if now - self._last_reconnect_probe < 1.0:
            return
        self._last_reconnect_probe = now
        self._reconnect_running = True
        threading.Thread(
            target=self._probe_reconnect_once, name="native-reconnect-probe", daemon=True
        ).start()

    def _probe_reconnect_once(self) -> None:
        try:
            if not self._closing and self.player_manager.try_reconnect():
                self.logger.info("reconnected to existing mpv")
        except (PlayerError, RuntimeError, OSError, ValueError):
            self.logger.debug("Reconnect probe failed", exc_info=True)
        finally:
            self._reconnect_running = False

    # ------------------------------------------------------------------
    # Qt properties
    # ------------------------------------------------------------------

    @Slot(result="QVariantList")
    def playbackEpisodes(self):
        current = self._player_view.get("current") or {}
        show = self._by_id.get(current.get("showId"), {})
        return [
            self._episode_display(episode)
            for season in show.get("seasons", [])
            for episode in season["episodes"]
        ]

    def _player_snapshot(self):
        view = vm.build_player_view(self._player_raw, self._episode_index, self.tmdb)
        cur = view.get("current")
        if not self.features["spoilers"] or not cur or not cur.get("inLibrary") or cur["kind"] == "movie":
            return view
        episode_match = self._episode_index[normalize_key(cur["path"])]

        def hidden(episode):
            return (
                episode
                and not (episode.get("progress") or {}).get("finished")
                and normalize_key(episode["path"]) not in self._revealed
            )

        if hidden(episode_match["episode"]):
            cur.update(
                episodeTitle="",
                stillUrl="",
                filename="",
                subtitle=cur["label"],
                hasRating=False,
                ratingText="",
                ratingVotes=0,
                rating=0,
                ratingSource="",
            )
        if hidden(episode_match.get("next")):
            cur["next"].update(title="", filename="")
            view["nextLabel"] = cur["next"]["label"]
        return view

    @Property("QVariantMap", notify=playerChanged)
    def playbackSummary(self) -> dict[str, Any]:
        return {k: self._player_view.get(k) for k in ("running", "connected", "paused", "idle", "current")}

    @Property("QVariantMap", notify=playerChanged)
    def playerTime(self) -> dict[str, Any]:
        return {
            key: self._player_view[key] for key in ("position", "positionText", "duration", "remainingText")
        }

    @Property("QVariantMap", notify=playerPanelChanged)
    def playerPanel(self) -> dict[str, Any]:
        return {
            key: value
            for key, value in self._player_view.items()
            if key not in ("tracks", "position", "positionText", "remainingText")
        }

    @Property("QVariantMap", notify=playerPanelChanged)
    def playerIndicator(self) -> dict[str, Any]:
        return self.playbackSummary

    def _notify_panel(self) -> None:
        # Position updates can reuse artwork, menus and tracks.
        if self._panel_source is not self._player_view:
            self._panel_source = self._player_view
            self.playerPanelChanged.emit()

    def _get_player(self) -> dict[str, Any]:
        return self._player_view

    player = Property("QVariantMap", _get_player, notify=playerChanged)

    def _refresh_player_view(self) -> None:
        view = self._player_snapshot()
        if view != self._player_view:
            self._player_view = view
            self.playerChanged.emit()
            self._update_header()
            self._sync_media_title()

    def _desired_media_title(self) -> tuple[str, str]:
        """Build the mpv title from the series, episode code and episode title."""
        path = self._playing_path()
        if not path:
            return "", ""
        current = self._player_view.get("current") or {}
        if not isinstance(current, dict) or not current.get("inLibrary"):
            return "", ""
        if not self._same_path(path, str(current.get("path") or "")):
            return "", ""
        show_title = str(current.get("showTitle") or "").strip()
        if not show_title:
            return "", ""
        if current.get("kind") == "movie":
            title = show_title
            year = str(current.get("yearText") or "").strip()
            if year and year not in title:
                title = f"{title} ({year})"
            return path, title
        parts = [show_title]
        label = str(current.get("label") or "").strip()
        if label:
            parts.append(label)
        episode_title = str(current.get("episodeTitle") or "").strip()
        if episode_title:
            parts.append(episode_title)
        return path, " · ".join(parts)

    def _sync_media_title(self, force: bool = False) -> None:
        if self._closing:
            return
        job = self._desired_media_title()
        path, title = job
        if not path or not title:
            return
        with self._media_title_lock:
            if self._closing:
                return
            if not force and (job == self._media_title_sent or job == self._media_title_pending):
                return
            self._media_title_seq += 1
            seq = self._media_title_seq
            self._media_title_pending = job
        threading.Thread(
            target=self._apply_media_title,
            args=(job, seq),
            name="native-media-title",
            daemon=True,
        ).start()

    def _apply_media_title(self, job: tuple[str, str], seq: int) -> None:
        path, title = job
        ok = False
        with self._media_title_apply_lock:
            with self._media_title_lock:
                if self._closing or seq != self._media_title_seq:
                    return
            try:
                ok = self.player_manager.set_media_title(path, title)
            except (PlayerError, RuntimeError, OSError):
                self.logger.debug("Could not update mpv title", exc_info=True)
                ok = False
            with self._media_title_lock:
                if self._closing or seq != self._media_title_seq:
                    return
                if self._media_title_pending == job:
                    self._media_title_pending = None
                if ok:
                    self._media_title_sent = job
                else:
                    try:
                        self.logger.debug("media title was not applied")
                    except (RuntimeError, OSError):
                        pass

    # ------------------------------------------------------------------
    # On-demand episode ratings
    # ------------------------------------------------------------------

    def _update_time_only(self, raw: dict[str, Any]) -> bool:
        if raw.get("position") == self._player_raw.get("position"):
            return False
        previous = self._player_raw.copy()
        previous["position"] = raw.get("position")
        if previous != raw:
            return False
        self._player_raw = raw
        self._player_view = vm.with_position(self._player_view, raw.get("position"))
        self._panel_source = self._player_view
        self.playerChanged.emit()
        return True

    def _sync_player(self) -> None:
        try:
            raw = self.player_manager.state()
        except (PlayerError, OSError):
            self.logger.exception("player state unavailable")
            return
        if raw == self._player_raw:
            return
        if self._update_time_only(raw):
            return
        old_playing_path = (
            self._player_raw.get("path")
            if (self._player_raw.get("running") and not self._player_raw.get("idle"))
            else ""
        )
        old_idle = self._player_raw.get("idle")
        old_paused = self._player_raw.get("paused")
        old_running = bool(self._player_raw.get("running"))
        self._player_raw = raw
        self._player_view = self._player_snapshot()
        self.playerChanged.emit()
        self._update_header()
        self._request_current_episode_ratings(raw)
        new_playing_path = raw.get("path") if (raw.get("running") and not raw.get("idle")) else ""
        playing_changed = old_playing_path != new_playing_path or old_running != bool(raw.get("running"))
        if playing_changed:
            self._cancel_hold()
            self._sync_media_title(force=True)
        else:
            self._sync_media_title()
        if playing_changed:
            if not raw.get("running"):
                self._pending_commands.clear()
            elif old_playing_path:
                self._pending_commands = deque(
                    cmd for cmd in self._pending_commands if cmd[0] not in FILE_ACTIONS
                )
            self._schedule_library_reload(600)
        if self._page == "status" and old_running != bool(raw.get("running")):
            self._refresh_status()
        elif self._page == "status" and (old_idle != raw.get("idle") or old_paused != raw.get("paused")):
            self._refresh_status()

    def _resume_target(self, path: str) -> tuple[float, dict[str, Any] | None]:
        episode_match = self._episode_index.get(normalize_key(path))
        if not episode_match:
            return 0.0, None
        return resume_position(episode_match["episode"], end_threshold(self.settings)), episode_match

    def _validate_play(self, path: str, show_id: str | None) -> tuple[str, float, str] | None:
        path = str(path or "")
        if not path:
            self.toast.emit(tr("Не указан видеофайл"), "error")
            return None
        episode_match = self._episode_index.get(normalize_key(path))
        if not episode_match:
            self.toast.emit(tr("Видео не найдено в библиотеке"), "error")
            return None
        if show_id and episode_match["show"]["id"] != show_id:
            self.toast.emit(tr("Файл не относится к выбранному видео"), "error")
            return None
        actual = episode_match["episode"]["path"]
        position, _ = self._resume_target(actual)
        return actual, position, episode_match["show"]["id"]

    def _start_play(self, actual_path: str, position: float, show_id: str) -> None:
        if self._player_busy:
            return
        self._player_busy = True
        self._style_path = self._level_path = ""
        self._player_busy_text = tr("Открываю видео…")
        self._emit_busy()
        self._selected_id = ""
        self._selected_view = {}
        self.selectedShowChanged.emit()
        self._set_page_internal("player")
        self._update_header()
        threading.Thread(
            target=self._play_worker,
            args=(actual_path, self.resume_start(position), show_id),
            name="native-player-play",
            daemon=True,
        ).start()

    def _play_worker(self, path: str, position: float, show_id: str) -> None:
        try:
            self.logger.info("play request")
            self.player_manager.play(path, position)
            if self._closing:
                return
            self.playFinished.emit(True, "")
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("play failed")
            if self._closing:
                return
            self.playFinished.emit(False, str(exc) or tr("Не удалось открыть видео"))

    @Slot(bool, str)
    def _on_play_finished(self, ok: bool, message: str) -> None:
        self._player_busy = False
        self._player_busy_text = ""
        # Publish the loaded file before the UI decides whether to leave fullscreen.
        self._sync_player()
        self._emit_busy()
        self._sync_media_title(force=True)
        if not ok:
            self.toast.emit(message or tr("Не удалось открыть видео"), "error")
        self._schedule_library_reload(650)
        if self._page == "status":
            self._refresh_status()

    @Slot(str)
    def playShow(self, show_id: str) -> None:
        if self._player_busy:
            return
        show = self._built_by_id.get(show_id)
        if not show or show.get("fileless"):
            return
        p = show.get("progress")
        if p:
            path = p.get("resume_path") or ""
        else:
            path = next((episode["path"] for episode in show["episodes"] if not episode.get("missing")), "")
        validated = self._validate_play(path, show_id)
        if validated:
            actual, position, sid = validated
            self._start_play(actual, position, sid)

    @Slot(str)
    def playShowNext(self, show_id: str) -> None:
        if self._player_busy:
            return
        show = self._built_by_id.get(show_id)
        if not show:
            return
        p = show.get("progress") or {}
        path = p.get("next_path") or ""
        validated = self._validate_play(path, show_id)
        if validated:
            actual, position, sid = validated
            self._start_play(actual, position, sid)

    @Slot(str, str, bool)
    def playEpisode(self, path: str, show_id: str, restart: bool) -> None:
        if self._player_busy:
            return
        validated = self._validate_play(path, show_id)
        if not validated:
            return
        actual, position, sid = validated
        if restart:
            position = 0.0
        self._start_play(actual, position, sid)

    @Slot()
    def launchPlayer(self) -> None:
        if self._player_busy:
            return
        self._player_busy = True
        self._player_busy_text = tr("Запускаю mpv…")
        self._emit_busy()
        threading.Thread(target=self._launch_worker, name="native-player-launch", daemon=True).start()

    def _launch_worker(self) -> None:
        try:
            self.player_manager.launch()
            if self._closing:
                return
            self.playFinished.emit(True, "")
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("launch failed")
            if self._closing:
                return
            self.playFinished.emit(False, str(exc) or tr("Не удалось запустить mpv"))

    @Slot()
    def quitMpv(self) -> None:
        if self._player_busy:
            return
        self._player_busy = True
        self._player_busy_text = tr("Закрываю mpv…")
        self._emit_busy()
        threading.Thread(target=self._quit_worker, name="native-player-quit", daemon=True).start()

    def _quit_worker(self) -> None:
        self._quit_failed = False
        try:
            self.player_manager.quit()
        except Exception:  # noqa: BLE001
            self._quit_failed = True
            self.logger.exception("quit failed")
        if self._closing:
            return
        self.quitFinished.emit()

    def _on_quit_finished(self) -> None:
        self._player_busy = False
        self._player_busy_text = ""
        self._emit_busy()
        self._sync_player()
        if self._quit_failed or self._player_raw.get("running"):
            self.toast.emit(tr("Не удалось закрыть mpv"), "error")
            return
        self.toast.emit(tr("mpv закрыт"), "success")
        if self._page == "player":
            # QML refreshes on playerState changes. Update the title immediately.
            self._update_header()
        self._schedule_library_reload(300)

    def enable_async_commands(self) -> None:
        """Use workers with an event loop and synchronous calls for direct clients."""
        self._async_commands = True

    def _discard_obsolete_commands(self) -> None:
        if self._player_busy:
            # Drop pending commands on file changes and shutdown.
            self._pending_commands.clear()

    def _enqueue_command(self, action: str, params: dict[str, Any]) -> None:
        # Only absolute seeks and volume settings can supersede earlier values.
        if (
            action in ("seek", "volume", "sub_delay")
            and self._pending_commands
            and self._pending_commands[-1][0] == action
        ):
            self._pending_commands.pop()
        self._pending_commands.append((action, params, self._command_path(action)))
        self._run_next_command()

    def _run_next_command(self) -> None:
        if self._command_active or self._closing or not self._pending_commands:
            return
        self._command_active = True
        threading.Thread(
            target=self._command_worker,
            args=self._pending_commands.popleft(),
            name="native-player-command",
            daemon=True,
        ).start()

    def _command_path(self, action: str) -> str | None:
        return (self._player_raw.get("path") or "") if action in FILE_ACTIONS else None

    def _command_worker(self, action: str, params: dict[str, Any], expected_path: str | None) -> None:
        if self._closing:
            return
        if self._player_busy:
            self._commandFinished.emit(action, "")
            return
        error = ""
        try:
            self.player_manager.command(action, params, expected_path=expected_path)
        except Exception as exc:
            self.logger.exception("player command failed: %s", action)
            error = str(exc) or tr("Команда не выполнена")
        if not self._closing:
            self._commandFinished.emit(action, error)

    @Slot(str, str)
    def _on_command_finished(self, action: str, error: str) -> None:
        self._command_active = False
        if self._closing or self._player_busy:
            return
        if error:
            self.toast.emit(error, "error")
        self._sync_player()
        if error and action in ("seek", "volume"):
            self.slidersReset.emit()
        if not error and action in ("seek", "seek_by", "next_episode", "audio", "subtitle"):
            self._schedule_library_reload(500 if action == "next_episode" else 900)
        self._run_next_command()

    def _command(self, action: str, params: dict[str, Any] | None = None) -> None:
        if self._player_busy:
            return
        if self._async_commands:
            if not self._closing:
                self._enqueue_command(action, params or {})
            return
        try:
            self.player_manager.command(action, params or {}, expected_path=self._command_path(action))
        except PlayerError as exc:
            self.toast.emit(str(exc) or tr("Команда не выполнена"), "error")
            return
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("player command failed: %s", action)
            self.toast.emit(str(exc) or tr("Команда не выполнена"), "error")
            return
        self._sync_player()
        if action in ("seek", "seek_by", "next_episode", "audio", "subtitle"):
            self._schedule_library_reload(900 if action != "next_episode" else 500)

    @Property(bool, notify=playerPanelChanged)
    def embeddedVideo(self):
        return bool(
            self._player_raw.get("embedded")
            and self._player_raw.get("path")
            and not self._player_raw.get("idle")
            and self._player_raw.get("running")
        )

    @Slot(str)
    def videoKey(self, key: str) -> None:
        if self.embeddedVideo and key in {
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
            self._command("keypress", {"key": key})

    @Slot(float)
    def setSpeed(self, speed):
        if 0.5 <= speed <= 3:
            self._command("speed", {"value": speed})

    @Slot(bool)
    def fastForward(self, held):
        if held == self._holding:
            return
        if held and (not self.embeddedVideo or self._player_busy or self._player_raw.get("paused")):
            return
        self._holding = held
        self._command("boost" if held else "end_boost")

    def _cancel_hold(self):
        self._space_down = False
        self._space_timer.stop()
        self.fastForward(False)

    @Slot(QObject)
    def bindPlaybackKeys(self, window):
        window.installEventFilter(self)

    def eventFilter(self, source, event):
        # A Shortcut fires on press and auto-repeat. Space needs both edges.
        if event.type() == QEvent.WindowDeactivate:
            self._cancel_hold()
        elif event.type() in (QEvent.KeyPress, QEvent.KeyRelease) and event.key() == Qt.Key_Space:
            if self._space_down:
                if event.type() == QEvent.KeyRelease and not event.isAutoRepeat():
                    tap = self._space_timer.isActive()
                    self._cancel_hold()
                    if tap and source.property("spaceEnabled"):
                        self.togglePause()
                return True
            if (
                event.type() == QEvent.KeyPress
                and not event.isAutoRepeat()
                and not event.modifiers()
                and source.property("spaceEnabled")
            ):
                self._space_down = True
                self._space_timer.start(350)
                return True
        return False

    @Slot()
    def togglePause(self) -> None:
        self._command("play_pause")

    @Slot(float)
    def seek(self, position: float) -> None:
        self._command("seek", {"position": float(position)})

    @Slot(float)
    def seekBy(self, delta: float) -> None:
        self._command("seek_by", {"delta": float(delta)})

    @Slot(float)
    def setVolume(self, value: float) -> None:
        self._command("volume", {"value": float(value)})

    @Slot(float)
    def adjustVolume(self, delta: float) -> None:
        self._command("volume_by", {"delta": delta})

    @Slot()
    def toggleMute(self) -> None:
        self._command("mute_toggle")

    @Slot(int)
    def selectAudio(self, track_id: int) -> None:
        self._remember_selected("audio", track_id)
        self._command("audio", {"id": int(track_id)})

    @Slot(str)
    def selectSubtitle(self, raw_id: str) -> None:
        text = str(raw_id)
        self._remember_selected("sub", text)
        if text in ("no", "off", "", "0"):
            self._command("subtitle", {"id": "no"})
        else:
            try:
                track_id = int(text)
            except ValueError:
                return
            self._command("subtitle", {"id": track_id})

    @Slot()
    def toggleSubtitles(self) -> None:
        self._command("subtitles_toggle")

    @Slot(str)
    def playerAction(self, command: str) -> None:
        if command in ("blur", "night", "sleep"):
            self._command(command)

    @Slot()
    def skipAccept(self) -> None:
        self._command("skip_accept")

    @Slot()
    def skipCancel(self) -> None:
        self._command("skip_cancel")

    @Slot()
    def nextEpisode(self) -> None:
        self._command("next_episode")
        self._schedule_library_reload(700)

    @staticmethod
    def _same_path(first: str, second: str) -> bool:
        first = str(first or "")
        second = str(second or "")
        if not first or not second:
            return first == second
        return os.path.normcase(os.path.normpath(first)) == os.path.normcase(os.path.normpath(second))

    def _playing_path(self) -> str:
        raw = self._player_raw
        if not raw.get("running") or raw.get("idle"):
            return ""
        path = raw.get("path")
        if not isinstance(path, str) or not path or "://" in path:
            return ""
        return path
