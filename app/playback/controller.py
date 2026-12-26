"""Launch, reconnect, play, advance and stop mpv."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any

from config import parse_bool
from desktop.navigation import Headings, Navigator
from desktop.state import (
    CatalogState,
    PlaybackSession,
    ViewState,
    WindowContext,
)
from desktop.status import StatusController
from i18n import tr
from media import normalize_key
from personal import Preferences
from playback.controls import CommandDispatcher
from playback.presentation import MediaTitles, PlayerPresenter
from player import PlayerError, PlayerManager
from tmdb import MetadataService


@dataclass(eq=False)
class PlaybackController:
    window: WindowContext
    state: ViewState
    headings: Headings
    now_playing: PlayerPresenter
    pages: Navigator
    player_manager: PlayerManager
    preferences: Preferences
    status_page: StatusController
    titles: MediaTitles

    def __post_init__(self) -> None:
        self.quit_failed = False

    def validate_play(self, path: str, show_id: str | None) -> tuple[str, float, str] | None:
        path = str(path or "")
        if not path:
            self.window.events.toast.emit(tr("Не указан видеофайл"), "error")
            return None
        episode_match = self.state.catalog.playable.get(normalize_key(path))
        if not episode_match:
            self.window.events.toast.emit(tr("Видео не найдено в библиотеке"), "error")
            return None
        if show_id and episode_match["show"]["id"] != show_id:
            self.window.events.toast.emit(tr("Файл не относится к выбранному видео"), "error")
            return None
        actual = episode_match["episode"]["path"]
        position, _ = self.state.catalog.resume_target(actual)
        return actual, position, episode_match["show"]["id"]

    def start_play(self, actual_path: str, position: float, show_id: str) -> None:
        session = self.state.session
        if session.busy:
            return
        session.busy = True
        session.style_path = session.level_path = ""
        session.busy_text = tr("Открываю видео…")
        self.window.events.busy_changed.emit()
        self.pages.leave_show()
        self.pages.change_page("player")
        self.headings.refresh()
        threading.Thread(
            target=self.play_worker,
            args=(actual_path, self.preferences.resume_start(position), show_id),
            name="native-player-play",
            daemon=True,
        ).start()

    def play_worker(self, path: str, position: float, show_id: str) -> None:
        try:
            self.window.logger.info("play request")
            self.player_manager.play(path, position)
            if self.window.lifetime.closing:
                return
            self.window.events.play_finished.emit(True, "")
        except Exception as exc:  # noqa: BLE001
            self.window.logger.exception("play failed")
            if self.window.lifetime.closing:
                return
            self.window.events.play_finished.emit(False, str(exc) or tr("Не удалось открыть видео"))

    def on_play_finished(self, ok: bool, message: str) -> None:
        self.state.session.busy = False
        self.state.session.busy_text = ""
        # Publish the loaded file before the UI decides whether to leave fullscreen.
        self.now_playing.sync()
        self.window.events.busy_changed.emit()
        self.titles.sync(force=True)
        if not ok:
            self.window.events.toast.emit(message or tr("Не удалось открыть видео"), "error")
        self.state.scan.schedule(650)
        if self.state.location.page == "status":
            self.status_page.refresh()

    def play_show(self, show_id: str) -> None:
        if self.state.session.busy:
            return
        show = self.state.catalog.shows.get(show_id)
        if not show or show.get("fileless"):
            return
        progress = show.get("progress")
        if progress:
            path = progress.get("resume_path") or ""
        else:
            path = next((episode["path"] for episode in show["episodes"] if not episode.get("missing")), "")
        validated = self.validate_play(path, show_id)
        if validated:
            actual, position, sid = validated
            self.start_play(actual, position, sid)

    def play_show_next(self, show_id: str) -> None:
        if self.state.session.busy:
            return
        show = self.state.catalog.shows.get(show_id)
        if not show:
            return
        progress = show.get("progress")
        path = (progress["next_path"] or "") if progress else ""
        validated = self.validate_play(path, show_id)
        if validated:
            actual, position, sid = validated
            self.start_play(actual, position, sid)

    def play_episode(self, path: str, show_id: str, restart: bool) -> None:
        if self.state.session.busy:
            return
        validated = self.validate_play(path, show_id)
        if not validated:
            return
        actual, position, sid = validated
        if restart:
            position = 0.0
        self.start_play(actual, position, sid)

    def launch_player(self) -> None:
        if self.state.session.busy:
            return
        self.state.session.busy = True
        self.state.session.busy_text = tr("Запускаю mpv…")
        self.window.events.busy_changed.emit()
        threading.Thread(target=self.launch_worker, name="native-player-launch", daemon=True).start()

    def launch_worker(self) -> None:
        try:
            self.player_manager.launch()
            if self.window.lifetime.closing:
                return
            self.window.events.play_finished.emit(True, "")
        except Exception as exc:  # noqa: BLE001
            self.window.logger.exception("launch failed")
            if self.window.lifetime.closing:
                return
            self.window.events.play_finished.emit(False, str(exc) or tr("Не удалось запустить mpv"))

    def quit_mpv(self) -> None:
        if self.state.session.busy:
            return
        self.state.session.busy = True
        self.state.session.busy_text = tr("Закрываю mpv…")
        self.window.events.busy_changed.emit()
        threading.Thread(target=self.quit_worker, name="native-player-quit", daemon=True).start()

    def quit_worker(self) -> None:
        self.quit_failed = False
        try:
            self.player_manager.quit()
        except Exception:  # noqa: BLE001
            self.quit_failed = True
            self.window.logger.exception("quit failed")
        if self.window.lifetime.closing:
            return
        self.window.events.quit_finished.emit()

    def on_quit_finished(self) -> None:
        self.state.session.busy = False
        self.state.session.busy_text = ""
        self.window.events.busy_changed.emit()
        self.now_playing.sync()
        if self.quit_failed or self.state.session.raw.get("running"):
            self.window.events.toast.emit(tr("Не удалось закрыть mpv"), "error")
            return
        self.window.events.toast.emit(tr("mpv закрыт"), "success")
        if self.state.location.page == "player":
            # QML refreshes on playerState changes. Update the title immediately.
            self.headings.refresh()
        self.state.scan.schedule(300)


@dataclass(eq=False)
class PlayerConnection:
    window: WindowContext
    player_manager: PlayerManager
    session: PlaybackSession

    def __post_init__(self) -> None:
        self.reconnect_running = False
        self.last_reconnect_probe = 0.0

    def reconnect_worker(self) -> None:
        try:
            if self.player_manager.try_reconnect():
                self.window.logger.info("reconnected to existing mpv")
        except Exception:  # noqa: BLE001
            self.window.logger.exception("reconnect failed")

    def clear_mpv_osd(self) -> None:
        """Clear a stale mpv on-screen message in the background."""
        if self.window.lifetime.closing:
            return
        threading.Thread(target=self.clear_osd_worker, name="native-clear-osd", daemon=True).start()

    def clear_osd_worker(self) -> None:
        try:
            self.player_manager.clear_osd()
        except (RuntimeError, OSError, PlayerError):
            self.window.logger.debug("player operation failed", exc_info=True)

    def probe_external_mpv(self) -> None:
        # Attach when a manually launched mpv opens the shared pipe
        # after the control center has already started.
        if self.window.lifetime.closing or self.reconnect_running:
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
            if not self.window.lifetime.closing and self.player_manager.try_reconnect():
                self.window.logger.info("reconnected to existing mpv")
        except (PlayerError, RuntimeError, OSError, ValueError):
            self.window.logger.debug("Reconnect probe failed", exc_info=True)
        finally:
            self.reconnect_running = False


@dataclass(eq=False)
class AutoplayController:
    window: WindowContext
    catalog: CatalogState
    commands: CommandDispatcher
    preferences: Preferences
    session: PlaybackSession
    settings: dict[str, Any]
    tmdb: MetadataService

    def __post_init__(self) -> None:
        self.plan: dict[str, Any] | None = None
        self.active_countdown: dict[str, Any] = {}

    @property
    def autoplay(self):
        return self.preferences.options.get("autoplay", parse_bool(self.settings["resume"]["auto_next"]))

    def set_autoplay(self, enabled):
        if self.preferences.save("autoplay", enabled):
            if not enabled and self.active_countdown:
                self.countdown_action(False)
            self.update()

    @property
    def countdown(self):
        return self.active_countdown

    def countdown_action(self, play):
        if self.active_countdown:
            self.commands.send("night-play" if play else "night-cancel")

    def update(self):
        raw = self.session.raw
        night = raw.get("night") or {}
        countdown = night if isinstance(night, dict) and night.get("seconds") else {}
        if countdown != self.active_countdown:
            self.active_countdown = countdown
            self.window.events.countdown_changed.emit()
        if self.session.busy:
            self.plan = None
            return
        if not isinstance(raw.get("night"), dict) or raw.get("idle") or not raw.get("connected"):
            self.plan = None
            return
        path = raw["path"]
        episode_match = self.catalog.playable.get(normalize_key(path))
        target = (
            episode_match and episode_match["next"] if self.autoplay and not raw.get("sleep_active") else None
        )
        if target and episode_match:
            here = episode_match["episode"]
            if (
                here["season"] == target["season"]
                and here["episode"]
                and target["episode"]
                and target["episode"] != here["episode"] + 1
            ):
                target = None
        dest = target["path"] if target else ""
        label = target["label"] if target else ""
        progress = target.get("progress") if target else None
        if target and (not self.preferences.features.get("spoilers") or (progress and progress["finished"])):
            title = ""
            tmdb = self.tmdb
            if tmdb is not None and episode_match is not None:
                try:
                    title = str(
                        tmdb.episode_title(episode_match["show"], target.get("season"), target.get("episode"))
                        or ""
                    )
                except (KeyError, AttributeError, TypeError, ValueError):
                    self.window.logger.exception("Invalid episode title in cache")
                    title = ""
            if title and title != label:
                label = f"{label} · {title}" if label else title
        plan = dict(
            current=path,
            path=dest,
            label=label,
            position=self.preferences.resume_start(self.catalog.resume_target(dest)[0]) if dest else 0,
        )
        if plan != self.plan:
            self.plan = plan
            self.commands.send("night_plan", plan)
