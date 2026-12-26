"""Read, persist and apply user preferences."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import i18n
from config import parse_bool
from desktop.state import CatalogState, ViewState, WindowContext, WindowEvents
from i18n import tr
from journal import Journal

if TYPE_CHECKING:
    from history.controller import HistoryController
    from library.presentation import LibraryGrid
    from library.scans import ScanController
    from playback.controller import AutoplayController
    from playback.controls import CommandDispatcher
    from playback.presentation import PlayerPresenter
    from playback.tracks import PlaybackStyles
    from tmdb import MetadataService


@dataclass(eq=False)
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


@dataclass(eq=False)
class SettingsController:
    state: ViewState
    window: WindowContext
    autoplay_actions: AutoplayController
    commands: CommandDispatcher
    grid: LibraryGrid
    history_actions: HistoryController
    now_playing: PlayerPresenter
    preferences: Preferences
    scans: ScanController
    styles: PlaybackStyles
    tmdb: MetadataService

    def set_feature(self, key, enabled):
        if key not in self.preferences.defaults or self.preferences.features[key] == enabled:
            return
        values = {**self.preferences.features, key: enabled}
        try:
            if key in ("record", "progress"):
                # Consume complete pending events under the previous policy.
                self.history_actions.finish_session()
            self.preferences.save_features(values)
        except (OSError, sqlite3.Error) as exc:
            self.window.logger.exception("Could not save feature settings")
            self.window.events.toast.emit(
                tr("Не удалось сохранить изменения: {}").format(type(exc).__name__), "error"
            )
            return
        if key == "spoilers":
            self.state.catalog.revealed.clear()
            self.scans.reload()
            self.autoplay_actions.update()
            self.window.events.selected_show_changed.emit()
            self.now_playing.refresh()
        if key == "filters" and not enabled:
            self.grid.set_filter("", "")
        if key == "collections" and not enabled:
            self.grid.set_filter("collection", "")
        if key == "tracks":
            self.state.session.track_path = ""
        if key == "online":
            self.tmdb.allow_downloads(enabled)
        if key in ("movie", "recent", "storage") or (key in ("autoScan", "online") and enabled):
            self.scans.reload(force_scan=True)
        if key == "custom":
            self.styles.apply_style()
        if key == "levels":
            self.state.session.level_path = ""
            self.styles.sync_levels(self.state.session.raw)
        if key == "intro" and self.state.session.raw.get("running"):
            self.window.events.toast.emit(tr("Настройка вступит в силу после перезапуска mpv"), "info")

    def set_language(self, code):
        if code not in ("ru", "en") or code == self.preferences.language_id:
            return
        if not self.preferences.set_language(code, self.state.location.selected_filters):
            return
        self.tmdb.set_language(code)
        self.window.events.language_changed.emit()
        if self.state.session.raw.get("connected"):
            self.commands.send("language")
        self.scans.refresh_language()

    def normalize_audio(self, enabled):
        if enabled == self.preferences.features["levels"]:
            self.state.session.level_path = ""
            self.styles.sync_levels(self.state.session.raw)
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
