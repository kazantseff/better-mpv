"""Edit library entries, configure folders and confirm file deletions."""

import os
import re
import secrets
import sqlite3
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import QUrl

import viewmodel as vm
from config import save_library_folders
from desktop.state import CatalogState, ScanState, ViewState, WindowContext, WindowEvents
from history.repository import HistoryRepository
from i18n import tr
from library import LibraryRoot
from library.scans import ScanController
from metadata.requests import MetadataRequests
from personal import Preferences
from player import PlayerManager
from recommendations.backlog import BacklogController
from tmdb import MetadataService

from .scanner import is_video_path, library_kind, normalize_key, scan_show

@dataclass(frozen=True)
class Video:
    path: Path
    device: int
    inode: int
    size: int
    modified: int

def inspect_video(path, roots):
    # Reject redirected directories, junctions and links, including targets
    # inside the same library. Keep the confirmed path as the deletion target.
    if not path.is_absolute() or not is_video_path(path.name) or ".." in path.parts:
        raise ValueError(tr("Недопустимый путь к видео"))
    if not any(root in path.parents for root in roots) or path.resolve(strict=True) != path:
        raise ValueError(tr("Файл вне папок библиотеки или доступен по ссылке"))
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError(tr("Удаление ссылок и специальных файлов недоступно"))
    return Video(path, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)

def snapshot(show, roots, playing):
    paths = dict.fromkeys(Path(episode["path"]) for episode in show["episodes"] if not episode.get("missing"))
    if not paths or (show["kind"] == "movie" and len(paths) != 1):
        raise ValueError(tr("Список файлов изменился. Обновите библиотеку."))
    if playing and any(normalize_key(path) == normalize_key(playing) for path in paths):
        raise ValueError(tr("Сначала закройте это видео в плеере"))
    return tuple(inspect_video(path, roots) for path in paths)

def validate_missing(keys, shows, roots):
    # Only remove the exact cards shown in the confirmation. A file may
    # have returned since the last scan, even with auto-scan disabled.
    for key in keys:
        title = shows.get(key)
        if not title or not title.get("missing"):
            raise ValueError(tr("Список файлов изменился. Проверьте его снова."))
        path = title["show_dir"]
        # Series directories can still contain subtitles after deletion.
        restored = (os.path.exists(path) if title["kind"] == "movie" else scan_show(
            path, sizes=False, dates=False, root_keys={normalize_key(library_root)
                                                       for library_root in roots}))
        if restored:
            raise ValueError(tr("Список файлов изменился. Проверьте его снова."))

@dataclass(frozen=True)
class DeletionPlan:
    key: str
    roots: tuple[Path, ...]
    files: tuple[Video, ...]

    @classmethod
    def capture(cls, show, roots, active):
        return cls(show["id"], roots, snapshot(show, roots, active))

    def execute(self, capture, shows, journal) -> tuple[str, str]:
        deleted = 0
        try:
            if capture(self.key) != self:
                raise ValueError(tr("Список файлов изменился. Проверьте его снова."))
            journal.retain_title(shows[self.key])
            for video in self.files:
                if inspect_video(video.path, self.roots) != video:
                    raise ValueError(tr("Файл изменился. Проверьте список снова."))
                video.path.unlink()
                deleted += 1
        except (OSError, RuntimeError, ValueError, sqlite3.Error) as error:
            return tr("Удалено файлов: {} из {}. {}").format(deleted, len(self.files), error), "error"
        return tr("Удалено видеофайлов: {}").format(deleted), "success"

@dataclass(eq=False)
class StorageActions:
    state: ViewState
    events: WindowEvents
    repository: HistoryRepository
    player_manager: PlayerManager
    preferences: Preferences
    scans: ScanController

    @property
    def storage(self):
        return vm.storage_report(self.state.catalog.shows, self.state.catalog.cards)

    def missing_titles(self):
        return [
            dict(id=card["id"], title=card["displayTitle"]) for card in self.state.catalog.all_cards
            if card.get("missing") and self.state.location.page in ("library", card["kind"])
        ]

    def remove_missing_titles(self, ids, erase):
        keys = set(ids)
        if not keys:
            return
        try:
            validate_missing(keys, self.state.catalog.shows, self.state.catalog.settings["library_roots"])
            self.repository.remove_titles(keys, erase)
        except (ValueError, sqlite3.Error) as exc:
            self.events.toast.emit(str(exc), "error")
        else:
            self.events.options_changed.emit()
            self.events.activity_changed.emit()
        self.scans.reload(force_scan=True)

    def deletion_snapshot(self, key):
        show = self.state.catalog.shows.get(key)
        if (self.state.location.page != "storage" or not show or show.get("missing") or show.get("fileless")
                or self.state.session.busy or self.state.scan.rescan_busy):
            raise ValueError(tr("Обновите библиотеку и повторите попытку"))
        if not self.preferences.features.get("storage"):
            raise ValueError(tr("Хранилище отключено"))
        roots = tuple(Path(root) for root in self.state.catalog.settings["library_roots"])
        state = self.player_manager.state()
        active = state.get("path") if state.get("running") and not state.get("idle") else None
        return DeletionPlan.capture(show, roots, active)

    def prepare_deletion(self, key):
        self.state.location.pending_deletion = None
        try:
            plan = self.deletion_snapshot(key)
        except (OSError, RuntimeError, ValueError) as exc:
            self.events.toast.emit(str(exc), "error")
            return {}
        token = secrets.token_hex(16)
        self.state.location.pending_deletion = token, plan
        return dict(token=token, title=self.state.catalog.cards[key]["displayTitle"],
                    kind=self.state.catalog.cards[key]["kind"], files=[str(file.path) for file in plan.files],
                    amount=vm.fmt_bytes(sum(file.size for file in plan.files)))

    def confirm_deletion(self, token):
        pending, self.state.location.pending_deletion = self.state.location.pending_deletion, None
        if not pending or pending[0] != token:
            return
        _, plan = pending
        message, kind = plan.execute(self.deletion_snapshot, self.state.catalog.shows, self.repository)
        if self.state.scan.asynchronous:
            self.scans.request_scan("deletion")
        else:
            self.scans.reload(force_scan=True)
        self.events.toast.emit(message, kind)

@dataclass(eq=False)
class FolderController:
    catalog: CatalogState
    scan_state: ScanState
    scans: ScanController

    @property
    def library_roots(self) -> list[LibraryRoot]:
        return self.catalog.roots

    @property
    def scan_active(self) -> bool:
        return self.scan_state.active

    def configured_folders(self) -> list[dict[str, Any]]:
        # Settings remain accessible before the first successful scan.
        scanned = {row["path"]: row for row in self.catalog.roots}
        return [{
            "path": path,
            "kind": library_kind(path, self.catalog.settings["library_kinds"]),
            "missing": path in scanned and not scanned[path]["exists"],
        } for path in self.catalog.settings["library_roots"]]

    def folder_url(self, path: str) -> QUrl:
        return QUrl.fromLocalFile(path)

    def selected_folder(self, url: QUrl) -> dict[str, Any]:
        if not url.isLocalFile() or not url.toLocalFile():
            return {}
        path = os.path.normpath(url.toLocalFile())
        return {
            "path": path,
            "kind": library_kind(path, self.catalog.settings["library_kinds"]),
            "missing": False,
        }

    def save_library_folders(self, folders: list[dict[str, str]]) -> str:
        if self.scan_state.active:
            return tr("Дождитесь завершения сканирования.")
        try:
            save_library_folders(self.catalog.settings, folders)
        except UnicodeError:
            return tr("Не удалось прочитать или записать resume_last.conf в кодировке UTF-8.")
        except ValueError as exc:
            return str(exc)
        except OSError as exc:
            return tr("Не удалось сохранить resume_last.conf. {}").format(exc.strerror or exc)
        self.scans.rescan()
        return ""

@dataclass(eq=False)
class EntryEditor:
    window: WindowContext
    catalog: CatalogState
    repository: HistoryRepository
    lookups: MetadataRequests
    preferences: Preferences
    backlog: BacklogController
    scans: ScanController
    tmdb: MetadataService

    def remove_entry(self, key):
        try:
            if self.repository.remove_entry(key):
                self.window.events.options_changed.emit()
                self.scans.reload()
        except sqlite3.Error:
            self.window.events.toast.emit(tr("Не удалось удалить запись"), "error")

    def rate_title(self, key, score):
        view = self.catalog.cards.get(key)
        if not view or not 0 <= score <= 10 or (view["fileless"] and not view["watched"]):
            return
        try:
            self.repository.rate(key, score)
            self.scans.reload()
        except sqlite3.Error:
            self.window.events.toast.emit(tr("Не удалось сохранить оценку"), "error")

    def fix_match(self, key, ref):
        show = self.catalog.shows.get(key)
        if not show or show.get("fileless"):
            return tr("Обновите библиотеку и повторите попытку")
        if ref and (not re.fullmatch(r"(movie|tv):[1-9][0-9]{0,9}", ref) or
                    (show["kind"] != "anime" and ref.startswith("movie:") != (show["kind"] == "movie"))):
            return tr("Выберите совпадение в TMDB")
        matches = dict(self.repository.options.get("matches", {}))
        if ref:
            matches[key] = ref
        else:
            matches.pop(key, None)
        if not self.preferences.save("matches", matches):
            return tr("Не удалось сохранить запись")
        self.scans.reload()
        corrected = show.copy()
        corrected["tmdb_ref"] = ref
        if self.preferences.features["online"] and show["kind"] != "movie" and not ref.startswith("movie:"):
            self.tmdb.request_episode_ratings(corrected, self.lookups.show_seasons(corrected), priority=True)
        return ""

    def save_entry(self, key, kind, title, watch_count, score, tmdb_ref="", pick_key="", why=""):
        """Return a localized error to the editor, or an empty string on success."""
        title = title.strip()
        if (kind not in ("series", "movie", "anime") or not 0 < len(title) <= 200 or not 0 <= watch_count <= 9999
                or not 0 <= score <= 10 or (score and not watch_count) or os.path.isabs(title) or "\\" in title):
            return tr("Проверьте название и оценку")
        if tmdb_ref and (not re.fullmatch(r"(movie|tv):[1-9][0-9]{0,9}", tmdb_ref) or
                         (kind != "anime" and tmdb_ref.startswith("movie:") != (kind == "movie"))):
            return tr("Проверьте название и оценку")
        creating = not key
        try:
            key = self.repository.save_entry(key, kind, title, watch_count, score, tmdb_ref)
        except ValueError as exc:
            return str(exc)
        except sqlite3.Error:
            return tr("Не удалось сохранить запись")
        if pick_key:
            error = self.backlog.move_to_library([(pick_key, key, why[:800])], notify=False)
            if error:
                # The protected backlog and SQLite cannot share a transaction.
                # Undo only a freshly created entry so Save can be retried safely.
                if creating:
                    try:
                        self.repository.remove_entry(key)
                    except sqlite3.Error:
                        self.window.logger.error("Could not undo a partial backlog transfer")
                    else:
                        return error
                self.scans.reload()
                return tr("Запись сохранена, но список на потом не обновлён")
        self.scans.reload()
        self.window.events.toast.emit(tr("Запись сохранена"), "success")
        return ""
