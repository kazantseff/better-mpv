"""Check providers, collect diagnostics and manage caches off the UI thread."""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import viewmodel as vm
from desktop.state import CatalogState, ScanState, WindowContext
from i18n import tr
from media import clear_intro_skip_cache
from player import PlayerManager
from tmdb import MetadataService, probe_providers

if TYPE_CHECKING:
    from library.scans import ScanController


@dataclass(eq=False)
class StatusController:
    window: WindowContext
    catalog: CatalogState
    player_manager: PlayerManager
    scan_state: ScanState
    settings: dict[str, Any]
    tmdb: MetadataService

    def __post_init__(self) -> None:
        self.started_at = time.time()
        self.checks: dict[str, Any] | None = None
        self.report: dict[str, Any] = {}
        self.checks_busy = False
        self.status_active = False
        self.status_pending = False

    @property
    def status_overview(self) -> dict[str, Any]:
        result = self.report.copy()
        if result.get("intro_skip"):
            intro = result["intro_skip"].copy()
            intro["entriesCount"] = len(intro.pop("entries"))
            result["intro_skip"] = intro
        return result

    def intro_entry(self, index: int) -> dict[str, Any]:
        entries = self.report.get("intro_skip", {}).get("entries", [])
        return entries[index] if 0 <= index < len(entries) else {}

    def check_apis(self) -> None:
        if self.checks_busy:
            return
        self.checks_busy = True
        self.window.events.busy_changed.emit()
        threading.Thread(target=self.check_worker, name="native-api-check", daemon=True).start()

    def check_worker(self) -> None:
        try:
            result = probe_providers(self.tmdb)
        except Exception as exc:  # noqa: BLE001
            self.window.logger.exception("api check failed")
            result = {"checked_at": int(time.time()), "providers": {}, "error": type(exc).__name__}
        if self.window.lifetime.closing:
            return
        self.window.events.checks_finished.emit(result)

    def on_checks_finished(self, result: dict[str, Any]) -> None:
        self.checks = result
        self.checks_busy = False
        self.window.events.busy_changed.emit()
        self.refresh()
        providers = (result or {}).get("providers") or {}
        all_ok = bool(providers) and all(
            bool(item.get("ok")) for item in providers.values() if isinstance(item, dict)
        )
        if all_ok:
            self.window.events.toast.emit(tr("Все API доступны"), "success")
        else:
            self.window.events.toast.emit(tr("Проверка завершена — есть замечания"), "info")

    def refresh(self) -> None:
        if self.catalog.snapshot is None:
            return
        if self.scan_state.asynchronous:
            if self.window.lifetime.closing:
                return
            if self.status_active:
                self.status_pending = True
                return
            self.status_active = True
            threading.Thread(target=self.status_worker, name="native-status", daemon=True).start()
            return
        self.on_status_finished(self.build_status())

    def status_worker(self) -> None:
        status = self.build_status()
        if not self.window.lifetime.closing:
            self.window.events.status_finished.emit(status)

    def build_status(self) -> dict[str, Any] | None:
        if self.catalog.snapshot is None:
            return None
        try:
            status = vm.build_status_view(
                settings=self.settings,
                built=self.catalog.snapshot,
                tmdb=self.tmdb,
                player_state=self.player_manager.state(),
                checks=self.checks,
                started_at=self.started_at,
            )
        except Exception:  # noqa: BLE001
            self.window.logger.exception("status build failed")
            return None
        return status

    def on_status_finished(self, status: dict[str, Any] | None) -> None:
        self.status_active = False
        if self.window.lifetime.closing:
            return
        if self.status_pending:
            self.status_pending = False
            self.refresh()
        if status is None:
            self.window.events.toast.emit(tr("Не удалось прочитать статус и кэш"), "error")
            return
        self.report = status
        self.window.events.status_changed.emit()


@dataclass(eq=False)
class CacheController:
    window: WindowContext
    scan_state: ScanState
    scans: ScanController
    settings: dict[str, Any]
    status_page: StatusController
    tmdb: MetadataService

    def __post_init__(self) -> None:
        self.cache_busy = ""

    def clear_cache(self, target: str) -> None:
        if self.cache_busy:
            return
        target = str(target or "").strip().lower()
        if target not in ("intro_skip", "posters", "all"):
            return
        self.cache_busy = target
        self.window.events.busy_changed.emit()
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
            self.window.logger.exception("cache cleanup failed")
            error = tr("Не удалось очистить кэш. Проверьте права доступа и занятость файлов.")
        if not self.window.lifetime.closing:
            self.window.events.cache_finished.emit(target, error, removed)

    def remove_cache_files(self, target: str) -> list[str]:
        cleared: list[str] = []
        if target in ("intro_skip", "all"):
            clear_intro_skip_cache(self.settings["intro_cache_file"])
            cleared.append("intro_skip")
        if target in ("posters", "all"):
            self.tmdb.clear_cache()
        return cleared

    def finish_cache_clear(self, target: str, error: str, cleared: list[str]) -> None:
        if self.window.lifetime.closing:
            return
        if error:
            # Reload actual state even after a partial cleanup.
            self.refresh_after_cache_clear(target)
            self.window.events.toast.emit(error, "error")
            return
        if target in ("posters", "all"):
            cleared.append("posters")
        self.window.logger.info("cache cleared: %s", ",".join(cleared))
        self.refresh_after_cache_clear(target)
        self.cache_success(target)

    def refresh_after_cache_clear(self, target: str) -> None:
        if target in ("posters", "all"):
            # Refresh cards without immediately downloading metadata again.
            self.scans.sync_metadata_state(self.tmdb.generation)
            self.scans.refresh_views()
        self.status_page.refresh()
        self.cache_busy = ""
        self.window.events.busy_changed.emit()

    def cache_success(self, target: str) -> None:
        if target == "intro_skip":
            self.window.events.toast.emit(tr("Кэш Intro Skip очищен"), "success")
        elif target == "posters":
            self.window.events.toast.emit(tr("Кэш постеров и метаданных очищен"), "success")
        else:
            self.window.events.toast.emit(tr("Кэши очищены"), "success")
