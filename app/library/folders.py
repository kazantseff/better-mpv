"""Validate folder changes and request an updated library."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QUrl

from config import save_library_folders
from desktop.state import CatalogState, ScanState
from i18n import tr
from library.models import LibraryRoot
from library.scans import ScanController
from media import library_kind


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
