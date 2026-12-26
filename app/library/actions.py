"""Prepare and confirm storage operations against a fresh snapshot."""

from __future__ import annotations

import secrets
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import viewmodel as vm
from desktop.events import WindowEvents
from desktop.state import CatalogState, NavigationState, PlaybackSession, ScanState
from history.repository import HistoryRepository
from i18n import tr
from library.scans import ScanController
from library.storage import DeletionPlan, validate_missing
from personal import Preferences
from player import PlayerManager


@dataclass(eq=False, kw_only=True)
class StorageActions:
    catalog: CatalogState
    events: WindowEvents
    repository: HistoryRepository
    location: NavigationState
    player_manager: PlayerManager
    preferences: Preferences
    scan_state: ScanState
    scans: ScanController
    session: PlaybackSession
    settings: dict[str, Any]

    @property
    def storage(self):
        return vm.storage_report(self.catalog.shows, self.catalog.cards)

    def missing_titles(self):
        return [
            dict(id=card["id"], title=card["displayTitle"])
            for card in self.catalog.all_cards
            if card.get("missing") and self.location.page in ("library", card["kind"])
        ]

    def remove_missing_titles(self, ids, erase):
        keys = set(ids)
        if not keys:
            return
        try:
            validate_missing(keys, self.catalog.shows, self.settings["library_roots"])
            self.repository.remove_titles(keys, erase)
        except (ValueError, sqlite3.Error) as exc:
            self.events.toast.emit(str(exc), "error")
        else:
            self.events.options_changed.emit()
            self.events.activity_changed.emit()
        self.scans.reload(force_scan=True)

    def deletion_snapshot(self, key):
        show = self.catalog.shows.get(key)
        if (
            self.location.page != "storage"
            or not show
            or show.get("missing")
            or show.get("fileless")
            or self.session.busy
            or self.scan_state.rescan_busy
        ):
            raise ValueError(tr("Обновите библиотеку и повторите попытку"))
        if not self.preferences.features.get("storage"):
            raise ValueError(tr("Хранилище отключено"))
        roots = tuple(Path(root) for root in self.settings["library_roots"])
        state = self.player_manager.state()
        active = state.get("path") if state.get("running") and not state.get("idle") else None
        return DeletionPlan.capture(show, roots, active)

    def prepare_deletion(self, key):
        self.location.pending_deletion = None
        try:
            plan = self.deletion_snapshot(key)
        except (OSError, RuntimeError, ValueError) as exc:
            self.events.toast.emit(str(exc), "error")
            return {}
        token = secrets.token_hex(16)
        self.location.pending_deletion = token, plan
        return dict(
            token=token,
            title=self.catalog.cards[key]["displayTitle"],
            kind=self.catalog.cards[key]["kind"],
            files=[str(file.path) for file in plan.files],
            amount=vm.fmt_bytes(sum(file.size for file in plan.files)),
        )

    def confirm_deletion(self, token):
        pending, self.location.pending_deletion = self.location.pending_deletion, None
        if not pending or pending[0] != token:
            return
        _, plan = pending
        message, kind = plan.execute(self.deletion_snapshot, self.catalog.shows, self.repository)
        if self.scan_state.asynchronous:
            self.scans.request_scan("deletion")
        else:
            self.scans.reload(force_scan=True)
        self.events.toast.emit(message, kind)
