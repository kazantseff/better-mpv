"""Remove requested caches and refresh affected views."""

from __future__ import annotations

import logging
import sqlite3
import threading
from dataclasses import dataclass
from typing import Any

from desktop.events import WindowEvents
from desktop.state import Lifetime, ScanState
from desktop.status import StatusController
from i18n import tr
from library.presentation import CatalogPresenter
from library.scans import ScanController
from media import clear_intro_skip_cache
from playback.presentation import PlayerPresenter
from tmdb import MetadataService


@dataclass(eq=False, kw_only=True)
class CacheController:
    events: WindowEvents
    lifetime: Lifetime
    logger: logging.Logger
    now_playing: PlayerPresenter
    scan_state: ScanState
    scans: ScanController
    settings: dict[str, Any]
    status_page: StatusController
    tmdb: MetadataService
    views: CatalogPresenter

    def __post_init__(self) -> None:
        self.cache_busy = ""

    def clear_cache(self, target: str) -> None:
        if self.cache_busy:
            return
        target = str(target or "").strip().lower()
        if target not in ("intro_skip", "posters", "all"):
            return
        self.cache_busy = target
        self.events.busy_changed.emit()
        if self.scan_state.asynchronous:
            threading.Thread(
                target=self.clear_worker, args=(target,), name="native-cache", daemon=True
            ).start()
        else:
            self.clear_worker(target)

    def clear_worker(self, target: str) -> None:
        error = ""
        removed = []
        try:
            removed = self.remove_cache_files(target)
        except (OSError, ValueError, sqlite3.Error):
            self.logger.exception("cache cleanup failed")
            error = tr("Не удалось очистить кэш. Проверьте права доступа и занятость файлов.")
        if not self.lifetime.closing:
            self.events.cache_finished.emit(target, error, removed)

    def remove_cache_files(self, target: str) -> list[str]:
        cleared: list[str] = []
        if target in ("intro_skip", "all"):
            clear_intro_skip_cache(self.settings["intro_cache_file"])
            cleared.append("intro_skip")
        if target in ("posters", "all"):
            self.tmdb.clear_cache()
        return cleared

    def finish_cache_clear(self, target: str, error: str, cleared: list[str]) -> None:
        if self.lifetime.closing:
            return
        if error:
            # Reload actual state even after a partial cleanup.
            self.refresh_after_cache_clear(target)
            self.events.toast.emit(error, "error")
            return
        if target in ("posters", "all"):
            cleared.append("posters")
        self.logger.info("cache cleared: %s", ",".join(cleared))
        self.refresh_after_cache_clear(target)
        self.cache_success(target)

    def refresh_after_cache_clear(self, target: str) -> None:
        if target in ("posters", "all"):
            # Refresh cards without immediately downloading metadata again.
            self.scans.sync_metadata_state(self.tmdb.generation)
            self.views.rebuild()
            self.now_playing.refresh()
        self.status_page.refresh()
        self.cache_busy = ""
        self.events.busy_changed.emit()

    def cache_success(self, target: str) -> None:
        if target == "intro_skip":
            self.events.toast.emit(tr("Кэш Intro Skip очищен"), "success")
        elif target == "posters":
            self.events.toast.emit(tr("Кэш постеров и метаданных очищен"), "success")
        else:
            self.events.toast.emit(tr("Кэши очищены"), "success")
