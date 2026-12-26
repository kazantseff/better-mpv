"""Edit, rate and match library titles."""

from __future__ import annotations

import logging
import os
import re
import sqlite3
from dataclasses import dataclass

from desktop.events import WindowEvents
from desktop.state import CatalogState
from history.repository import HistoryRepository
from i18n import tr
from library.scans import ScanController
from metadata.requests import MetadataRequests
from personal import Preferences
from recommendations import Recommendations
from tmdb import MetadataService


@dataclass(eq=False, kw_only=True)
class EntryEditor:
    catalog: CatalogState
    events: WindowEvents
    repository: HistoryRepository
    logger: logging.Logger
    lookups: MetadataRequests
    preferences: Preferences
    recommendations: Recommendations
    scans: ScanController
    tmdb: MetadataService

    def remove_entry(self, key):
        try:
            if self.repository.remove_entry(key):
                self.events.options_changed.emit()
                self.scans.reload()
        except sqlite3.Error:
            self.events.toast.emit(tr("Не удалось удалить запись"), "error")

    def rate_title(self, key, score):
        view = self.catalog.cards.get(key)
        if not view or not 0 <= score <= 10 or (view["fileless"] and not view["watched"]):
            return
        try:
            self.repository.rate(key, score)
            self.scans.reload()
        except sqlite3.Error:
            self.events.toast.emit(tr("Не удалось сохранить оценку"), "error")

    def fix_match(self, key, ref):
        show = self.catalog.shows.get(key)
        if not show or show.get("fileless"):
            return tr("Обновите библиотеку и повторите попытку")
        if ref and (
            not re.fullmatch(r"(movie|tv):[1-9][0-9]{0,9}", ref)
            or (show["kind"] != "anime" and ref.startswith("movie:") != (show["kind"] == "movie"))
        ):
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
        if (
            kind not in ("series", "movie", "anime")
            or not 0 < len(title) <= 200
            or not 0 <= watch_count <= 9999
            or not 0 <= score <= 10
            or (score and not watch_count)
            or os.path.isabs(title)
            or "\\" in title
        ):
            return tr("Проверьте название и оценку")
        if tmdb_ref and (
            not re.fullmatch(r"(movie|tv):[1-9][0-9]{0,9}", tmdb_ref)
            or (kind != "anime" and tmdb_ref.startswith("movie:") != (kind == "movie"))
        ):
            return tr("Проверьте название и оценку")
        creating = not key
        try:
            key = self.repository.save_entry(key, kind, title, watch_count, score, tmdb_ref)
        except ValueError as exc:
            return str(exc)
        except sqlite3.Error:
            return tr("Не удалось сохранить запись")
        if pick_key:
            error = self.recommendations.backlog_store.move_to_library(
                [(pick_key, key, why[:800])], notify=False
            )
            if error:
                # The protected backlog and SQLite cannot share a transaction.
                # Undo only a freshly created entry so Save can be retried safely.
                if creating:
                    try:
                        self.repository.remove_entry(key)
                    except sqlite3.Error:
                        self.logger.error("Could not undo a partial backlog transfer")
                    else:
                        return error
                self.scans.reload()
                return tr("Запись сохранена, но список на потом не обновлён")
        self.scans.reload()
        self.events.toast.emit(tr("Запись сохранена"), "success")
        return ""
