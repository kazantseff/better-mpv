"""Configure library roots and guard storage operations with fresh confirmation snapshots."""

from __future__ import annotations

import os
import secrets
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QUrl

import storage_delete
import viewmodel as vm
from config import save_library_folders
from desktop.events import WindowEvents
from desktop.state import CatalogState, NavigationState, PlaybackSession, ScanState
from history.repository import HistoryRepository
from i18n import tr
from library.models import LibraryRoot
from library.scans import ScanController
from media import library_kind
from personal import Preferences
from player import PlayerManager

from .scanner import normalize_key, scan_show


def validate_missing(keys, shows, roots):
    # Only remove the exact cards shown in the confirmation. A file may
    # have returned since the last scan, even with auto-scan disabled.
    for key in keys:
        title = shows.get(key)
        if not title or not title.get("missing"):
            raise ValueError(tr("Список файлов изменился. Проверьте его снова."))
        path = title["show_dir"]
        # Series directories can still contain subtitles after deletion.
        restored = (
            os.path.exists(path)
            if title["kind"] == "movie"
            else scan_show(
                path,
                sizes=False,
                dates=False,
                root_keys={normalize_key(library_root) for library_root in roots},
            )
        )
        if restored:
            raise ValueError(tr("Список файлов изменился. Проверьте его снова."))


@dataclass(frozen=True)
class DeletionPlan:
    key: str
    roots: tuple[Path, ...]
    files: tuple[storage_delete.Video, ...]

    @classmethod
    def capture(cls, show, roots, active):
        return cls(show["id"], roots, storage_delete.snapshot(show, roots, active))

    def execute(self, capture, shows, journal) -> tuple[str, str]:
        deleted = 0
        try:
            if capture(self.key) != self:
                raise ValueError(tr("Список файлов изменился. Проверьте его снова."))
            journal.retain_title(shows[self.key])
            for video in self.files:
                if storage_delete.inspect_video(video.path, self.roots) != video:
                    raise ValueError(tr("Файл изменился. Проверьте список снова."))
                video.path.unlink()
                deleted += 1
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
            return tr("Удалено файлов: {} из {}. {}").format(deleted, len(self.files), error), "error"
        return tr("Удалено видеофайлов: {}").format(deleted), "success"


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


@dataclass(eq=False, kw_only=True)
class FolderController:
    catalog: CatalogState
    scan_state: ScanState
    scans: ScanController
    settings: dict[str, Any]

    @property
    def library_roots(self) -> list[LibraryRoot]:
        return self.catalog.roots

    @property
    def scan_active(self) -> bool:
        return self.scan_state.active

    def configured_folders(self) -> list[dict[str, Any]]:
        # Settings remain accessible before the first successful scan.
        scanned = {row["path"]: row for row in self.catalog.roots}
        return [
            {
                "path": path,
                "kind": library_kind(path, self.settings["library_kinds"]),
                "missing": path in scanned and not scanned[path]["exists"],
            }
            for path in self.settings["library_roots"]
        ]

    def folder_url(self, path: str) -> QUrl:
        return QUrl.fromLocalFile(path)

    def selected_folder(self, url: QUrl) -> dict[str, Any]:
        if not url.isLocalFile() or not url.toLocalFile():
            return {}
        path = os.path.normpath(url.toLocalFile())
        return {"path": path, "kind": library_kind(path, self.settings["library_kinds"]), "missing": False}

    def save_library_folders(self, folders: list[dict[str, str]]) -> str:
        if self.scan_state.active:
            return tr("Дождитесь завершения сканирования.")
        try:
            save_library_folders(self.settings, folders)
        except UnicodeError:
            return tr("Не удалось прочитать или записать resume_last.conf в кодировке UTF-8.")
        except ValueError as exc:
            return str(exc)
        except OSError as exc:
            return tr("Не удалось сохранить resume_last.conf. {}").format(exc.strerror or exc)
        self.scans.rescan()
        return ""
