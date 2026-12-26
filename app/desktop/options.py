"""Apply changes that affect multiple desktop components."""

from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass
from typing import Any

import i18n
from desktop.events import WindowEvents
from desktop.headings import Headings
from desktop.state import CatalogState, NavigationState, PlaybackSession, ScanState
from desktop.status import StatusController
from history.controller import HistoryController
from i18n import tr
from journal import Journal
from library.grid import LibraryGrid
from library.presentation import CatalogPresenter
from library.scans import ScanController
from personal import Preferences
from playback.autoplay import AutoplayController
from playback.dispatch import CommandDispatcher
from playback.presentation import PlayerPresenter
from playback.styles import PlaybackStyles
from tmdb import MetadataService


@dataclass(eq=False, kw_only=True)
class SettingsController:
    autoplay_actions: AutoplayController
    catalog: CatalogState
    commands: CommandDispatcher
    events: WindowEvents
    grid: LibraryGrid
    headings: Headings
    history_actions: HistoryController
    journal: Journal
    location: NavigationState
    logger: logging.Logger
    now_playing: PlayerPresenter
    preferences: Preferences
    scan_state: ScanState
    scans: ScanController
    session: PlaybackSession
    settings: dict[str, Any]
    status_page: StatusController
    styles: PlaybackStyles
    tmdb: MetadataService
    views: CatalogPresenter

    def set_feature(self, key, enabled):
        if key not in self.preferences.defaults or self.preferences.features[key] == enabled:
            return
        values = {**self.preferences.features, key: enabled}
        try:
            if key in ("record", "progress"):
                # Consume complete pending events under the previous policy.
                self.history_actions.ingest(drain=True)
                self.journal.finish_session()
            self.journal.save("features", values)
        except (OSError, sqlite3.Error) as exc:
            self.logger.exception("Could not save feature settings")
            self.events.toast.emit(
                tr("Не удалось сохранить изменения: {}").format(type(exc).__name__), "error"
            )
            return
        self.settings["features"] = values
        self.events.options_changed.emit()
        if key == "spoilers":
            self.catalog.revealed.clear()
            self.scans.reload()
            self.autoplay_actions.update()
            self.events.selected_show_changed.emit()
            self.now_playing.refresh()
        if key == "filters" and not enabled:
            self.grid.set_filter("", "")
        if key == "collections" and not enabled:
            self.grid.set_filter("collection", "")
        if key == "tracks":
            self.session.track_path = ""
        if key == "online":
            self.tmdb.allow_downloads(enabled)
        if key in ("movie", "recent", "storage") or (key in ("autoScan", "online") and enabled):
            self.scans.reload(force_scan=True)
        if key == "custom":
            self.styles.apply_style()
        if key == "levels":
            self.session.level_path = ""
            self.styles.sync_levels(self.session.raw)
        if key == "intro" and self.session.raw.get("running"):
            self.events.toast.emit(tr("Настройка вступит в силу после перезапуска mpv"), "info")

    def set_language(self, code):
        if code not in ("ru", "en") or code == self.preferences.language_id:
            return
        try:
            i18n.save_preference(self.settings["control_dir"], code)
        except OSError as exc:
            self.events.toast.emit(tr("Не удалось сохранить изменения: {}").format(exc), "error")
            return
        statuses = ("Не начато", "В процессе", "Просмотрено")
        status = next(
            (
                status_label
                for status_label in statuses
                if tr(status_label) == self.location.selected_filters.get("status")
            ),
            None,
        )
        i18n.set_language(code)
        self.settings["language"] = code
        if status:
            self.location.selected_filters["status"] = tr(status)
        # TMDB genre names are language-specific. A stale selection hides results.
        self.location.selected_filters.pop("genre", None)
        self.events.filters_changed.emit()
        self.events.filter_selection_changed.emit()
        self.tmdb.set_language(code)
        self.events.language_changed.emit()
        self.language_changed()

    def language_changed(self) -> None:
        if self.session.raw.get("connected"):
            self.commands.send("language")
        self.views.invalidate()
        self.headings.refresh(force=True)
        self.now_playing.refresh()
        self.events.activity_changed.emit()
        self.events.storage_changed.emit()
        if self.status_page.report or self.status_page.status_active:
            self.status_page.refresh()
        # A fresh scan also regenerates season names and cached movie labels.
        if self.scan_state.asynchronous:
            self.scans.request_scan("language")
        else:
            self.scans.reload(force_scan=True)

    def normalize_audio(self, enabled):
        if enabled == self.preferences.features["levels"]:
            self.session.level_path = ""
            self.styles.sync_levels(self.session.raw)
        else:
            self.set_feature("levels", enabled)

    def save_subtitles(self, font, size, color, outline, position):
        style = {}
        if font:
            if not (
                10 <= size <= 100
                and 0 <= outline <= 8
                and 0 <= position <= 100
                and re.fullmatch("#[0-9a-fA-F]{6}", color)
            ):
                return
            style = {
                "sub-font": font,
                "sub-font-size": size,
                "sub-color": color,
                "sub-outline-size": outline,
                "sub-pos": position,
                "sub-ass-override": "force",
            }
        if self.preferences.save("sub_style", style):
            if self.preferences.features["custom"] == bool(style):
                self.styles.apply_style()
            else:
                self.set_feature("custom", bool(style))
