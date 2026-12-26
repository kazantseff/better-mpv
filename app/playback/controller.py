"""Validate and coordinate player launch, play and quit requests."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

from desktop.events import WindowEvents
from desktop.headings import Headings
from desktop.pages import Navigator
from desktop.state import CatalogState, Lifetime, NavigationState, PlaybackSession, ScanState
from desktop.status import StatusController
from i18n import tr
from media import normalize_key
from personal import Preferences
from playback.presentation import PlayerPresenter
from playback.titles import MediaTitles
from player import PlayerManager


@dataclass(eq=False, kw_only=True)
class PlaybackController:
    catalog: CatalogState
    events: WindowEvents
    headings: Headings
    lifetime: Lifetime
    location: NavigationState
    logger: logging.Logger
    now_playing: PlayerPresenter
    pages: Navigator
    player_manager: PlayerManager
    preferences: Preferences
    scan_state: ScanState
    session: PlaybackSession
    status_page: StatusController
    titles: MediaTitles

    def __post_init__(self) -> None:
        self.quit_failed = False

    def validate_play(self, path: str, show_id: str | None) -> tuple[str, float, str] | None:
        path = str(path or "")
        if not path:
            self.events.toast.emit(tr("Не указан видеофайл"), "error")
            return None
        episode_match = self.catalog.playable.get(normalize_key(path))
        if not episode_match:
            self.events.toast.emit(tr("Видео не найдено в библиотеке"), "error")
            return None
        if show_id and episode_match["show"]["id"] != show_id:
            self.events.toast.emit(tr("Файл не относится к выбранному видео"), "error")
            return None
        actual = episode_match["episode"]["path"]
        position, _ = self.catalog.resume_target(actual)
        return actual, position, episode_match["show"]["id"]

    def start_play(self, actual_path: str, position: float, show_id: str) -> None:
        if self.session.busy:
            return
        self.session.busy = True
        self.session.style_path = self.session.level_path = ""
        self.session.busy_text = tr("Открываю видео…")
        self.events.busy_changed.emit()
        self.location.selected_id = ""
        self.location.selected_view = None
        self.events.selected_show_changed.emit()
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
            self.logger.info("play request")
            self.player_manager.play(path, position)
            if self.lifetime.closing:
                return
            self.events.play_finished.emit(True, "")
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("play failed")
            if self.lifetime.closing:
                return
            self.events.play_finished.emit(False, str(exc) or tr("Не удалось открыть видео"))

    def on_play_finished(self, ok: bool, message: str) -> None:
        self.session.busy = False
        self.session.busy_text = ""
        # Publish the loaded file before the UI decides whether to leave fullscreen.
        self.now_playing.sync()
        self.events.busy_changed.emit()
        self.titles.sync(force=True)
        if not ok:
            self.events.toast.emit(message or tr("Не удалось открыть видео"), "error")
        self.scan_state.schedule(650)
        if self.location.page == "status":
            self.status_page.refresh()

    def play_show(self, show_id: str) -> None:
        if self.session.busy:
            return
        show = self.catalog.shows.get(show_id)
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
        if self.session.busy:
            return
        show = self.catalog.shows.get(show_id)
        if not show:
            return
        progress = show.get("progress")
        path = (progress["next_path"] or "") if progress else ""
        validated = self.validate_play(path, show_id)
        if validated:
            actual, position, sid = validated
            self.start_play(actual, position, sid)

    def play_episode(self, path: str, show_id: str, restart: bool) -> None:
        if self.session.busy:
            return
        validated = self.validate_play(path, show_id)
        if not validated:
            return
        actual, position, sid = validated
        if restart:
            position = 0.0
        self.start_play(actual, position, sid)

    def launch_player(self) -> None:
        if self.session.busy:
            return
        self.session.busy = True
        self.session.busy_text = tr("Запускаю mpv…")
        self.events.busy_changed.emit()
        threading.Thread(target=self.launch_worker, name="native-player-launch", daemon=True).start()

    def launch_worker(self) -> None:
        try:
            self.player_manager.launch()
            if self.lifetime.closing:
                return
            self.events.play_finished.emit(True, "")
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("launch failed")
            if self.lifetime.closing:
                return
            self.events.play_finished.emit(False, str(exc) or tr("Не удалось запустить mpv"))

    def quit_mpv(self) -> None:
        if self.session.busy:
            return
        self.session.busy = True
        self.session.busy_text = tr("Закрываю mpv…")
        self.events.busy_changed.emit()
        threading.Thread(target=self.quit_worker, name="native-player-quit", daemon=True).start()

    def quit_worker(self) -> None:
        self.quit_failed = False
        try:
            self.player_manager.quit()
        except Exception:  # noqa: BLE001
            self.quit_failed = True
            self.logger.exception("quit failed")
        if self.lifetime.closing:
            return
        self.events.quit_finished.emit()

    def on_quit_finished(self) -> None:
        self.session.busy = False
        self.session.busy_text = ""
        self.events.busy_changed.emit()
        self.now_playing.sync()
        if self.quit_failed or self.session.raw.get("running"):
            self.events.toast.emit(tr("Не удалось закрыть mpv"), "error")
            return
        self.events.toast.emit(tr("mpv закрыт"), "success")
        if self.location.page == "player":
            # QML refreshes on playerState changes. Update the title immediately.
            self.headings.refresh()
        self.scan_state.schedule(300)
