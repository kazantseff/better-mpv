"""Read and persist per-user desktop preferences."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

import i18n
from config import parse_bool
from desktop.events import WindowEvents
from desktop.state import CatalogState
from i18n import tr
from journal import Journal


@dataclass(eq=False, kw_only=True)
class Preferences:
    catalog: CatalogState
    events: WindowEvents
    journal: Journal
    settings: dict[str, Any]

    def __post_init__(self) -> None:
        self.settings["language"] = i18n.read_preference(self.settings["control_dir"])
        i18n.set_language(self.language_id)
        self.defaults = dict(
            series=True,
            anime=True,
            autoScan=True,
            tracks=True,
            record=True,
            progress=True,
            online=True,
            spoilers=False,
            filters=True,
            collections=True,
            marks=True,
            movie=True,
            recent=True,
            history=True,
            stats=True,
            storage=True,
            resume=True,
            levels=False,
            custom=bool(self.options.get("sub_style")),
            intro=parse_bool(self.settings["intro"].get("enabled"), True),
            blur=True,
            night=True,
            sleep=True,
            continuePage=True,
            shortcuts=True,
        )
        self.settings["features"] = self.defaults | self.options.get("features", {})

    @property
    def options(self) -> dict[str, Any]:
        return self.journal.options

    def save_features(self, values: dict[str, bool]) -> None:
        self.journal.save("features", values)
        self.settings["features"] = values
        self.events.options_changed.emit()

    def set_language(self, code: str, selected_filters: dict[str, str]) -> bool:
        try:
            i18n.save_preference(self.settings["control_dir"], code)
        except OSError as exc:
            self.events.toast.emit(tr("Не удалось сохранить изменения: {}").format(exc), "error")
            return False
        statuses = ("Не начато", "В процессе", "Просмотрено")
        status = next(
            (status_label for status_label in statuses if tr(status_label) == selected_filters.get("status")),
            None,
        )
        i18n.set_language(code)
        self.settings["language"] = code
        if status:
            selected_filters["status"] = tr(status)
        # TMDB genre names are language-specific. A stale selection hides results.
        selected_filters.pop("genre", None)
        self.events.filters_changed.emit()
        self.events.filter_selection_changed.emit()
        return True

    def save(self, name, value):
        try:
            self.journal.save(name, value)
        except sqlite3.Error as exc:
            self.events.toast.emit(tr("Не удалось сохранить изменения: {}").format(exc), "error")
            return False
        self.events.options_changed.emit()
        return True

    @property
    def following(self):
        return list(self.options.get("following", {}))

    def follow_releases(self, key, follow):
        show = self.catalog.shows.get(key)
        if not show or show["kind"] == "movie" or show.get("tmdb_ref", "").startswith("movie:"):
            return
        keys = dict.fromkeys(self.following, True)
        if follow:
            keys[key] = True
        else:
            keys.pop(key, None)
        self.save("following", keys)

    @property
    def language_id(self):
        return self.settings["language"]

    @property
    def translations(self):
        return i18n.ENGLISH if self.language_id == "en" else {}

    @property
    def theme_id(self):
        return "dark" if self.options.get("theme") == "dark" else "light"

    def set_theme(self, theme_id):
        if theme_id in ("light", "dark") and theme_id != self.theme_id:
            if self.save("theme", theme_id):
                self.events.theme_changed.emit()

    @property
    def features(self):
        return self.settings["features"]

    @property
    def rewind_seconds(self):
        return self.options.get("rewind", 7)

    def set_rewind(self, seconds):
        if seconds in (0, 5, 7, 10, 15):
            self.save("rewind", seconds)

    def resume_start(self, position):
        return max(0, position - self.rewind_seconds) if self.features["resume"] else 0
