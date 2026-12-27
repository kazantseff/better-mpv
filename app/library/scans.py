"""Coalesce scan requests and publish worker results on the Qt thread."""

import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import NamedTuple

from desktop import ViewState, WindowContext
from desktop.status import StatusController
from i18n import tr
from library import CatalogSnapshot
from library.matching import entry_matches
from library.presentation import CatalogPresenter
from media import CatalogIndex, MediaLibrary
from playback.presentation import PlayerPresenter
from tmdb import MetadataService
from views import ShowView

class ScanPublication(NamedTuple):
    catalog: CatalogSnapshot
    cards: list[ShowView]
    progress_mtime: tuple
    generation: int
    catalog_index: CatalogIndex

@dataclass(eq=False)
class ScanController:
    state: ViewState
    window: WindowContext
    views: CatalogPresenter
    library: MediaLibrary
    now_playing: PlayerPresenter
    status_page: StatusController
    tmdb: MetadataService

    def __post_init__(self) -> None:
        self.last_scan = time.monotonic()
        self.scan_pending: set[str] = set()
        self.scan_epoch = self.tmdb.cache_epoch

    def poll_folders(self) -> None:
        if (self.state.scan.asynchronous and self.views.preferences.features["autoScan"] and not self.state.scan.active
                and self.state.catalog.settings["library_roots"] and time.monotonic() - self.last_scan >= 30):
            self.last_scan = time.monotonic()
            self.request_scan("folders")

    def poll_updates(self) -> None:
        if self.sync_metadata_state(self.tmdb.generation) and self.state.catalog.snapshot is not None:
            self.refresh_views()
            if self.state.location.page == "status":
                self.status_page.refresh()
        # mpv writes watch_progress.json every two seconds.
        mtime = self.file_mtime()
        if mtime != self.state.scan.progress_mtime:
            self.state.scan.progress_mtime = mtime
            self.state.scan.schedule(120)

    def file_mtime(self) -> tuple:
        stamps: list[tuple[int, int] | None] = []
        for key in ("resume_state_file", "resume_legacy_state_file"):
            path = self.state.catalog.settings.get(key)
            if path:
                try:
                    info = os.stat(path)
                    stamps.append((info.st_mtime_ns, info.st_size))
                except OSError:
                    stamps.append(None)
        return tuple(stamps)

    def enable_async_scans(self) -> None:
        """Scan off the GUI thread and publish snapshots on the Qt thread."""
        self.state.scan.asynchronous = True

    def request_scan(self, reason: str) -> None:
        if self.window.lifetime.closing:
            return
        self.scan_pending.add(reason)
        self.scan_epoch = self.tmdb.cache_epoch
        self.start_pending_scan()

    def start_pending_scan(self) -> None:
        if self.state.scan.active:
            return
        # Coalesce requests into a single scan. A full directory rescan
        # takes precedence over a progress refresh.
        reasons, self.scan_pending = self.scan_pending, set()
        self.state.scan.active = True
        self.window.events.scan_active_changed.emit()
        threading.Thread(target=self.scan_worker, args=(reasons, self.scan_epoch), name="native-scan",
                         daemon=True).start()

    def scan_worker(self, reasons: set[str], epoch: int) -> None:
        result = None
        error = ""
        try:
            mtime = self.file_mtime()
            if "folders" in reasons:
                self.library.expire_scan()
            built = self.library.build(force_scan=bool(reasons & {"initial", "rescan", "deletion", "language"}))
            if not self.window.lifetime.closing and self.views.preferences.features["online"]:
                shows = built.get("shows") or []
                if reasons == {"folders"}:
                    # A failed lookup still leaves a card in the catalog. Only retry
                    # recorded failures so clearing the cache doesn't refill it.
                    retries = self.tmdb.retry_keys()
                    shows = [
                        show for show in shows if show["id"] not in self.state.catalog.shows or (
                            retries and self.tmdb.cache_key(show) in retries)
                    ]
                if shows or reasons != {"folders"}:
                    self.tmdb.prefetch(shows, expected_epoch=epoch, retry_failed="refresh" in reasons)
            generation = self.tmdb.generation
            views = self.views.updated_cards(built, generation)
            result = ScanPublication(built, views, mtime, generation, self.state.catalog.index.update(built))
        except Exception as exc:
            self.window.logger.exception("library scan failed")
            error = str(exc) or tr("Ошибка загрузки библиотеки")
        if not self.window.lifetime.closing:
            self.window.events.scan_finished.emit(reasons, result, error)

    def finish_scan(self, reasons: set[str], result: ScanPublication | None, error: str) -> None:
        if self.window.lifetime.closing:
            return
        if error:
            self.state.scan.library_error = error
            self.window.events.library_error_changed.emit()
            self.window.events.toast.emit(error, "error")
        else:
            assert result is not None
            built, views, mtime, generation, indices = result
            self.install_library(built, indices)
            # Progress or artwork may have changed during the scan.
            if mtime != self.state.scan.progress_mtime:
                self.scan_pending.add("progress")
            if generation != self.tmdb.generation:
                self.views.rebuild()
            else:
                self.views.publish(views)
            if not self.scan_pending:
                self._sync_entries()
            self.now_playing.refresh()
            if "refresh" in reasons:
                self.now_playing.sync()
            if (self.state.location.page == "status" or "rescan" in reasons
                    or ("refresh" in reasons and self.status_page.report)):
                self.status_page.refresh()

        self._finish_requests(reasons, error)
        self.state.scan.active = False
        if self.scan_pending:
            self.start_pending_scan()
        else:
            self.window.events.scan_active_changed.emit()

    def _finish_requests(self, reasons: set[str], error: str) -> None:
        if "initial" in reasons:
            self.state.scan.loading = False
            self.window.events.loading_changed.emit()
            self.views.headings.refresh(force=True)
        if reasons & {"refresh", "rescan"}:
            if "refresh" in reasons:
                self.state.scan.refresh_busy = False
            if "rescan" in reasons:
                self.state.scan.rescan_busy = False
            self.window.events.busy_changed.emit()
            if not error:
                message = tr("Библиотека пересканирована") if "rescan" in reasons else tr("Данные обновлены")
                self.window.events.toast.emit(message, "success")

    def reload(self, force_scan: bool = False, initial: bool = False) -> None:
        scan = self.state.scan
        if scan.asynchronous:
            self.request_scan("initial" if initial else "rescan" if force_scan else "progress")
            return
        try:
            built = self.library.build(force_scan=force_scan)
        except Exception as exc:  # noqa: BLE001
            self.window.logger.exception("library build failed")
            scan.library_error = str(exc) or tr("Ошибка загрузки библиотеки")
            scan.loading = False
            self.window.events.loading_changed.emit()
            self.window.events.library_error_changed.emit()
            if not initial:
                self.window.events.toast.emit(scan.library_error, "error")
            return
        self.install_library(built)
        self.refresh_views()
        if initial:
            self._finish_requests({"initial"}, "")

    def install_library(self, built: CatalogSnapshot, index: CatalogIndex | None = None) -> None:
        catalog = self.state.catalog
        catalog.snapshot = built
        catalog.revision = built.get("catalog_revision")
        self.state.scan.views_pending = True
        roots = built.get("roots") or []
        if roots != catalog.roots:
            catalog.roots = roots
            self.window.events.roots_changed.emit()
        self.state.scan.library_error = ""
        self.window.events.library_error_changed.emit()

        catalog.index = index if index is not None else catalog.index.update(built)
        self.views.lookups.request_current_episode_ratings(self.state.session.raw)
        self.state.scan.progress_mtime = self.file_mtime()

        generation_before_prefetch = self.tmdb.generation
        # The asynchronous worker already started the downloads.
        if not self.state.scan.asynchronous and self.views.preferences.features["online"]:
            self.tmdb.prefetch(built.get("shows") or [])
        self.sync_metadata_state(generation_before_prefetch)

    def sync_metadata_state(self, generation: int) -> bool:
        scan = self.state.scan
        changed = generation != scan.metadata_generation
        scan.metadata_generation = generation
        fetching = self.tmdb.is_fetching()
        if fetching != scan.fetching_metadata:
            scan.fetching_metadata = fetching
            self.window.events.meta_changed.emit()
            return True
        return changed

    def refresh_views(self) -> None:
        self.views.rebuild()
        if not self.state.scan.active:
            self._sync_entries()
        self.now_playing.refresh()

    def _sync_entries(self) -> None:
        # A localized match may appear only after background metadata arrives.
        catalog = self.state.catalog
        links = entry_matches(catalog.all_cards, allow_names=not self.state.scan.fetching_metadata)
        if not links or not self.library.repository:
            return
        try:
            self.library.repository.attach_entries(links, catalog.shows)
        except (sqlite3.Error, ValueError):
            self.window.logger.exception("Could not attach manual library entries")
            self.window.events.toast.emit(tr("Не удалось сохранить запись"), "error")
            return
        location = self.state.location
        location.selected_id = links.get(location.selected_id, location.selected_id)
        self.window.events.options_changed.emit()
        self.reload()

    def refresh_language(self) -> None:
        self.views.invalidate()
        self.views.headings.refresh(force=True)
        self.now_playing.refresh()
        self.window.events.activity_changed.emit()
        self.window.events.storage_changed.emit()
        if self.status_page.report or self.status_page.status_active:
            self.status_page.refresh()
        # A fresh scan also regenerates season names and cached movie labels.
        if self.state.scan.asynchronous:
            self.request_scan("language")
        else:
            self.reload(force_scan=True)

    def scheduled_reload(self) -> None:
        if self.state.scan.asynchronous:
            self.request_scan("progress")
            return
        self.reload(force_scan=False)
        if self.state.location.page == "status":
            self.status_page.refresh()

    def manual_refresh(self) -> None:
        self._manual_scan(full=False)

    def rescan(self) -> None:
        self._manual_scan(full=True)

    def _manual_scan(self, *, full: bool) -> None:
        scan = self.state.scan
        reason = "rescan" if full else "refresh"
        if full:
            if scan.rescan_busy:
                return
            scan.rescan_busy = True
        else:
            if scan.refresh_busy:
                return
            scan.refresh_busy = True
        self.window.events.busy_changed.emit()
        if scan.asynchronous:
            self.request_scan(reason)
            return
        self.reload(force_scan=full)
        if not full:
            self.now_playing.sync()
        if full or self.status_page.report:
            self.status_page.refresh()
        self._finish_requests({reason}, scan.library_error)
