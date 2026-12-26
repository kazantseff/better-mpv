"""Coalesce scan requests and publish worker results on the Qt thread."""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Any, NamedTuple

from desktop.events import WindowEvents
from desktop.pages import Headings
from desktop.state import CatalogState, Lifetime, NavigationState, PlaybackSession, ScanState
from desktop.status import StatusController
from i18n import tr
from library.index import CatalogIndex
from library.models import CatalogSnapshot
from library.presentation import CatalogPresenter
from media import MediaLibrary
from metadata.requests import MetadataRequests
from personal import Preferences
from playback.presentation import PlayerPresenter
from tmdb import MetadataService
from views.models import ShowView


class ScanPublication(NamedTuple):
    catalog: CatalogSnapshot
    cards: list[ShowView]
    progress_mtime: tuple
    generation: int
    catalog_index: CatalogIndex


@dataclass(eq=False, kw_only=True)
class ScanController:
    catalog: CatalogState
    events: WindowEvents
    headings: Headings
    library: MediaLibrary
    lifetime: Lifetime
    location: NavigationState
    logger: logging.Logger
    lookups: MetadataRequests
    now_playing: PlayerPresenter
    preferences: Preferences
    scan_state: ScanState
    session: PlaybackSession
    settings: dict[str, Any]
    status_page: StatusController
    tmdb: MetadataService
    views: CatalogPresenter

    def __post_init__(self) -> None:
        self.last_scan = time.monotonic()
        self.scan_pending: set[str] = set()
        self.scan_epoch = self.tmdb.cache_epoch

    def poll_folders(self) -> None:
        if (
            self.scan_state.asynchronous
            and self.preferences.features["autoScan"]
            and not self.scan_state.active
            and self.settings["library_roots"]
            and time.monotonic() - self.last_scan >= 30
        ):
            self.last_scan = time.monotonic()
            self.request_scan("folders")

    def poll_updates(self) -> None:
        if self.sync_metadata_state(self.tmdb.generation) and self.catalog.snapshot is not None:
            self.refresh_views()
            if self.location.page == "status":
                self.status_page.refresh()
        # mpv writes watch_progress.json every two seconds.
        mtime = self.file_mtime()
        if mtime != self.scan_state.progress_mtime:
            self.scan_state.progress_mtime = mtime
            self.scan_state.schedule(120)

    def file_mtime(self) -> tuple:
        stamps: list[tuple[int, int] | None] = []
        for key in ("resume_state_file", "resume_legacy_state_file"):
            path = self.settings.get(key)
            if path:
                try:
                    info = os.stat(path)
                    stamps.append((info.st_mtime_ns, info.st_size))
                except OSError:
                    stamps.append(None)
        return tuple(stamps)

    def enable_async_scans(self) -> None:
        """Scan off the GUI thread and publish snapshots on the Qt thread."""
        self.scan_state.asynchronous = True

    def request_scan(self, reason: str) -> None:
        if self.lifetime.closing:
            return
        self.scan_pending.add(reason)
        self.scan_epoch = self.tmdb.cache_epoch
        self.start_pending_scan()

    def start_pending_scan(self) -> None:
        if self.scan_state.active:
            return
        # Coalesce requests into a single scan. A full directory rescan
        # takes precedence over a progress refresh.
        reasons, self.scan_pending = self.scan_pending, set()
        self.scan_state.active = True
        self.events.scan_active_changed.emit()
        threading.Thread(
            target=self.scan_worker,
            args=(reasons, self.scan_epoch),
            name="native-scan",
            daemon=True,
        ).start()

    def scan_worker(self, reasons: set[str], epoch: int) -> None:
        result = None
        error = ""
        try:
            mtime = self.file_mtime()
            if "folders" in reasons:
                self.library.expire_scan()
            built = self.library.build(
                force_scan=bool(reasons & {"initial", "rescan", "deletion", "language"})
            )
            if not self.lifetime.closing and self.preferences.features["online"]:
                shows = built.get("shows") or []
                if reasons == {"folders"}:
                    shows = [show for show in shows if show["id"] not in self.catalog.shows]
                if shows or reasons != {"folders"}:
                    self.tmdb.prefetch(shows, expected_epoch=epoch)
            generation = self.tmdb.generation
            views = self.views.updated_cards(built, generation)
            result = ScanPublication(built, views, mtime, generation, self.catalog.index.update(built))
        except Exception as exc:
            self.logger.exception("library scan failed")
            error = str(exc) or tr("Ошибка загрузки библиотеки")
        if not self.lifetime.closing:
            self.events.scan_finished.emit(reasons, result, error)

    def finish_scan(self, reasons: set[str], result: ScanPublication | None, error: str) -> None:
        if self.lifetime.closing:
            return
        if error:
            self.scan_state.library_error = error
            self.events.library_error_changed.emit()
            self.events.toast.emit(error, "error")
        else:
            assert result is not None
            built, views, mtime, generation, indices = result
            self.install_library(built)
            self.catalog.index = indices
            self.lookups.request_current_episode_ratings(self.session.raw)
            self.prefetch_metadata(built)
            # Progress or artwork may have changed during the scan.
            if mtime != self.scan_state.progress_mtime:
                self.scan_pending.add("progress")
            if generation != self.tmdb.generation:
                self.views.rebuild()
            else:
                self.views.publish(views)
            self.now_playing.refresh()
            if "refresh" in reasons:
                self.now_playing.sync()
            if (
                self.location.page == "status"
                or "rescan" in reasons
                or ("refresh" in reasons and self.status_page.report)
            ):
                self.status_page.refresh()

        if "initial" in reasons:
            self.scan_state.loading = False
            self.events.loading_changed.emit()
            self.headings.refresh(force=True)
        if "refresh" in reasons or "rescan" in reasons:
            if "refresh" in reasons:
                self.scan_state.refresh_busy = False
            if "rescan" in reasons:
                self.scan_state.rescan_busy = False
            self.events.busy_changed.emit()
            if not error:
                message = tr("Библиотека пересканирована") if "rescan" in reasons else tr("Данные обновлены")
                self.events.toast.emit(message, "success")
        self.scan_state.active = False
        if self.scan_pending:
            self.start_pending_scan()
        else:
            self.events.scan_active_changed.emit()

    def reload(self, force_scan: bool = False, initial: bool = False) -> None:
        if self.scan_state.asynchronous:
            self.request_scan("initial" if initial else "rescan" if force_scan else "progress")
            return
        try:
            built = self.library.build(force_scan=force_scan)
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("library build failed")
            self.scan_state.library_error = str(exc) or tr("Ошибка загрузки библиотеки")
            self.scan_state.loading = False
            self.events.loading_changed.emit()
            self.events.library_error_changed.emit()
            if not initial:
                self.events.toast.emit(self.scan_state.library_error, "error")
            return
        self.install_library(built)
        self.finish_synchronous_scan(built, initial)

    def install_library(self, built: CatalogSnapshot) -> None:
        self.catalog.snapshot = built
        self.catalog.revision = built.get("catalog_revision")
        self.scan_state.views_pending = True
        roots = built.get("roots") or []
        if roots != self.catalog.roots:
            self.catalog.roots = roots
            self.events.roots_changed.emit()
        self.scan_state.library_error = ""
        self.events.library_error_changed.emit()

    def finish_synchronous_scan(self, built: CatalogSnapshot, initial: bool) -> None:
        self.catalog.index = self.catalog.index.update(built)
        self.lookups.request_current_episode_ratings(self.session.raw)
        self.prefetch_metadata(built)
        self.finish_library_reload(initial)

    def prefetch_metadata(self, built: CatalogSnapshot) -> None:
        self.scan_state.progress_mtime = self.file_mtime()

        generation_before_prefetch = self.tmdb.generation
        # The asynchronous worker already started the downloads.
        if not self.scan_state.asynchronous and self.preferences.features["online"]:
            self.tmdb.prefetch(built.get("shows") or [])
        self.sync_metadata_state(generation_before_prefetch)

    def sync_metadata_state(self, generation: int) -> bool:
        changed = generation != self.scan_state.metadata_generation
        self.scan_state.metadata_generation = generation
        fetching = self.tmdb.is_fetching()
        if fetching != self.scan_state.fetching_metadata:
            self.scan_state.fetching_metadata = fetching
            self.events.meta_changed.emit()
            return True
        return changed

    def refresh_views(self) -> None:
        self.views.rebuild()
        self.now_playing.refresh()

    def finish_library_reload(self, initial: bool) -> None:
        self.refresh_views()
        if initial:
            self.scan_state.loading = False
            self.events.loading_changed.emit()
            self.headings.refresh(force=True)

    def refresh_language(self) -> None:
        self.views.invalidate()
        self.headings.refresh(force=True)
        self.now_playing.refresh()
        self.events.activity_changed.emit()
        self.events.storage_changed.emit()
        if self.status_page.report or self.status_page.status_active:
            self.status_page.refresh()
        # A fresh scan also regenerates season names and cached movie labels.
        if self.scan_state.asynchronous:
            self.request_scan("language")
        else:
            self.reload(force_scan=True)

    def scheduled_reload(self) -> None:
        if self.scan_state.asynchronous:
            self.request_scan("progress")
            return
        self.reload(force_scan=False)
        if self.location.page == "status":
            self.status_page.refresh()

    def manual_refresh(self) -> None:
        if self.scan_state.refresh_busy:
            return
        self.scan_state.refresh_busy = True
        self.events.busy_changed.emit()
        if self.scan_state.asynchronous:
            self.request_scan("refresh")
            return
        self.reload(force_scan=False)
        self.now_playing.sync()
        if self.status_page.report:
            self.status_page.refresh()
        self.scan_state.refresh_busy = False
        self.events.busy_changed.emit()
        if self.scan_state.library_error:
            return
        self.events.toast.emit(tr("Данные обновлены"), "success")

    def rescan(self) -> None:
        if self.scan_state.rescan_busy:
            return
        self.scan_state.rescan_busy = True
        self.events.busy_changed.emit()
        if self.scan_state.asynchronous:
            self.request_scan("rescan")
            return
        self.reload(force_scan=True)
        self.status_page.refresh()
        self.scan_state.rescan_busy = False
        self.events.busy_changed.emit()
        if self.scan_state.library_error:
            return
        self.events.toast.emit(tr("Библиотека пересканирована"), "success")
