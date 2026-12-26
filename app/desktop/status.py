"""Collect player and service diagnostics off the UI thread."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

import viewmodel as vm
from desktop.events import WindowEvents
from desktop.state import CatalogState, Lifetime, ScanState
from i18n import tr
from player import PlayerManager
from tmdb import MetadataService, probe_providers


@dataclass(eq=False, kw_only=True)
class StatusController:
    catalog: CatalogState
    events: WindowEvents
    lifetime: Lifetime
    logger: logging.Logger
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
        self.events.busy_changed.emit()
        threading.Thread(target=self.check_worker, name="native-api-check", daemon=True).start()

    def check_worker(self) -> None:
        try:
            result = probe_providers(self.tmdb)
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("api check failed")
            result = {"checked_at": int(time.time()), "providers": {}, "error": type(exc).__name__}
        if self.lifetime.closing:
            return
        self.events.checks_finished.emit(result)

    def on_checks_finished(self, result: dict[str, Any]) -> None:
        self.checks = result
        self.checks_busy = False
        self.events.busy_changed.emit()
        self.refresh()
        providers = (result or {}).get("providers") or {}
        all_ok = bool(providers) and all(
            bool(item.get("ok")) for item in providers.values() if isinstance(item, dict)
        )
        if all_ok:
            self.events.toast.emit(tr("Все API доступны"), "success")
        else:
            self.events.toast.emit(tr("Проверка завершена — есть замечания"), "info")

    def refresh(self) -> None:
        if self.catalog.snapshot is None:
            return
        if self.scan_state.asynchronous:
            if self.lifetime.closing:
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
        if not self.lifetime.closing:
            self.events.status_finished.emit(status)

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
            self.logger.exception("status build failed")
            return None
        return status

    def on_status_finished(self, status: dict[str, Any] | None) -> None:
        self.status_active = False
        if self.lifetime.closing:
            return
        if self.status_pending:
            self.status_pending = False
            self.refresh()
        if status is None:
            self.events.toast.emit(tr("Не удалось прочитать статус и кэш"), "error")
            return
        self.report = status
        self.events.status_changed.emit()
