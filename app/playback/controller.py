"""Launch, reconnect, play, advance and stop mpv."""

import threading
import time
from dataclasses import dataclass
from typing import Any

from config import parse_bool
from desktop import CatalogState, PlaybackSession, ViewState, WindowContext
from desktop.status import StatusController
from history.controller import HistoryController
from i18n import tr
from library.presentation import CatalogPresenter
from media import normalize_key
from personal import Preferences
from playback.controls import CommandDispatcher
from playback.presentation import PlayerPresenter
from player import PlayerError, PlayerManager
from tmdb import MetadataService

@dataclass(eq=False)
class PlaybackController:
    state: ViewState
    window: WindowContext
    views: CatalogPresenter
    now_playing: PlayerPresenter
    player_manager: PlayerManager
    status_page: StatusController
    history: HistoryController

    def __post_init__(self) -> None:
        self.quit_failed = False
        self.pending_outro: tuple[str, float, str | None] | None = None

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
        self._open_player(actual_path, position)

    def launch_player(self) -> None:
        self._open_player()

    def play_after_outro(self, path: str) -> None:
        session = self.state.session
        raw = session.raw
        source = raw["path"]
        match = self.state.catalog.playable.get(normalize_key(source))
        following = match and match["next"]
        if (session.busy or not raw.get("embedded") or raw["idle"] or not match or match["show"]["kind"] == "movie"
                or not following or following["path"] != path or not 0 < raw["outro_end"] <= raw["position"]):
            return
        position, _ = self.state.catalog.resume_target(path)
        self.pending_outro = self.history.outro_source(raw)
        self._open_player(path, position, after_outro=source)

    def _open_player(self, path: str | None = None, position: float = 0.0, *, after_outro: str = "") -> None:
        session = self.state.session
        if session.busy:
            return
        session.busy = True
        if path is not None:
            session.style_path = session.level_path = ""
            session.picture_file = None
        session.busy_text = tr("Запускаю mpv…") if path is None else tr("Открываю видео…")
        self.window.events.busy_changed.emit()
        if path is not None:
            # Advancing the current playback from PiP must leave the library tab open.
            if not after_outro:
                self.views.pages.leave_show()
                self.views.pages.change_page("player")
                self.views.headings.refresh()
            position = self.views.preferences.resume_start(position)
        action = "launch" if path is None else "play"

        def run() -> None:
            try:
                if path is None:
                    self.player_manager.launch()
                elif after_outro:
                    self.player_manager.play(path, position, after_outro=after_outro)
                else:
                    self.window.logger.info("play request")
                    self.player_manager.play(path, position)
                ok, message = True, ""
            except Exception as exc:
                self.window.logger.exception("%s failed", action)
                fallback = tr("Не удалось запустить mpv") if path is None else tr("Не удалось открыть видео")
                ok, message = False, str(exc) or fallback
            if not self.window.lifetime.closing:
                self.window.events.play_finished.emit(ok, message)

        threading.Thread(target=run, name=f"native-player-{action}", daemon=True).start()

    def on_play_finished(self, ok: bool, message: str) -> None:
        outro, self.pending_outro = self.pending_outro, None
        if ok and outro:
            self.history.complete_outro(*outro)
        self.state.session.busy = False
        self.state.session.busy_text = ""
        # Publish the loaded file before the UI decides whether to leave fullscreen.
        self.now_playing.sync()
        self.window.events.busy_changed.emit()
        self.now_playing.titles.sync(force=True)
        if not ok:
            self.window.events.toast.emit(message or tr("Не удалось открыть видео"), "error")
        self.state.scan.schedule(650)
        if self.state.location.page == "status":
            self.status_page.refresh()

    def play_show(self, show_id: str) -> None:
        show = self.state.catalog.shows.get(show_id)
        if not show or show.get("fileless"):
            return
        progress = show.get("progress")
        if progress:
            path = progress.get("resume_path") or ""
        else:
            path = next((item["path"] for item in show["episodes"] if not item.get("missing")), "")
        self.play_episode(path, show_id, restart=False)

    def play_show_next(self, show_id: str) -> None:
        show = self.state.catalog.shows.get(show_id)
        if show:
            progress = show.get("progress")
            self.play_episode((progress["next_path"] or "") if progress else "", show_id, restart=False)

    def play_episode(self, path: str, show_id: str, restart: bool) -> None:
        if not self.state.session.busy and (target := self.validate_play(path, show_id)):
            actual, position, sid = target
            self.start_play(actual, 0.0 if restart else position, sid)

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
            self.views.headings.refresh()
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
    tmdb: MetadataService

    def __post_init__(self) -> None:
        self.plan: dict[str, Any] | None = None
        self.active_countdown: dict[str, Any] = {}

    @property
    def autoplay(self):
        return self.preferences.options.get("autoplay", parse_bool(self.catalog.settings["resume"]["auto_next"]))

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
        target = (episode_match and episode_match["next"] if self.autoplay and not raw.get("sleep_active") else None)
        if target and episode_match:
            here = episode_match["episode"]
            if (here["season"] == target["season"] and here["episode"] and target["episode"]
                    and target["episode"] != here["episode"] + 1):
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
                        tmdb.episode_title(episode_match["show"], target.get("season"), target.get("episode")) or "")
                except (KeyError, AttributeError, TypeError, ValueError):
                    self.window.logger.exception("Invalid episode title in cache")
                    title = ""
            if title and title != label:
                label = f"{label} · {title}" if label else title
        plan = dict(current=path, path=dest, label=label,
                    position=self.preferences.resume_start(self.catalog.resume_target(dest)[0]) if dest else 0)
        if plan != self.plan:
            self.plan = plan
            self.commands.send("night_plan", plan)
