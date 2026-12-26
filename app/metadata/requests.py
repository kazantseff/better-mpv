"""Coordinate metadata requests for the selected title, player and release calendar."""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from datetime import date

from PySide6.QtCore import Property, QObject, Signal, Slot

from desktop.state import QVARIANT_LIST, ViewState, WindowContext
from i18n import tr
from library.models import LibraryShow
from media import normalize_key
from personal import Preferences
from playback.state import PlayerState
from tmdb import MetadataService, ProviderError


@dataclass(eq=False)
class MetadataRequests:
    state: ViewState
    window: WindowContext
    preferences: Preferences
    tmdb: MetadataService

    def __post_init__(self) -> None:
        self.suggestion_seq = 0
        self.suggestion_slots = threading.BoundedSemaphore(2)

    def cancel_suggestions(self):
        self.suggestion_seq += 1

    def suggest_titles(self, kind, text):
        self.cancel_suggestions()
        seq = self.suggestion_seq
        query = text.strip()
        if (
            kind not in ("movie", "series", "anime")
            or not 2 <= len(query) <= 200
            or not self.preferences.features["online"]
            or os.path.isabs(query)
            or "\\" in query
        ):
            return 0

        def cancelled():
            return self.window.lifetime.closing or seq != self.suggestion_seq

        def lookup():
            with self.suggestion_slots:
                if cancelled():
                    return
                results, error = [], ""
                try:
                    results = self.tmdb.suggest_titles(kind, query, cancelled)
                except ProviderError as exc:
                    error = "token" if str(exc) == "no_token" else "network"
                except (OSError, KeyError, TypeError, ValueError, AttributeError):
                    self.window.logger.exception("Invalid title search response")
                    error = "network"
                if not cancelled():
                    self.window.events.title_suggestions.emit(seq, results, error)

        threading.Thread(target=lookup, name="title-search", daemon=True).start()
        return seq

    def request_season_ratings(self, season: int) -> None:
        """Prioritize ratings for the selected season."""
        if not self.preferences.features.get("online", True):
            return
        raw = self.state.catalog.shows.get(self.state.location.selected_id)
        if not raw:
            return
        try:
            season_number = int(season)
        except (TypeError, ValueError):
            return
        try:
            self.tmdb.request_episode_ratings(raw, [season_number], priority=True)
        except (OSError, ValueError, TypeError, RuntimeError):
            self.window.logger.exception("episode ratings request failed")

    def show_seasons(self, raw: LibraryShow) -> list[int]:
        seasons: list[int] = []
        for episode in raw.get("episodes") or []:
            if not isinstance(episode, dict):
                continue
            try:
                season = int(episode.get("season") or 0)
            except (TypeError, ValueError):
                continue
            if season not in seasons:
                seasons.append(season)
        if not seasons:
            for info in raw.get("seasons") or []:
                if not isinstance(info, dict):
                    continue
                try:
                    season = int(info.get("season") or 0)
                except (TypeError, ValueError):
                    continue
                if season not in seasons:
                    seasons.append(season)
        return seasons

    def preferred_season(self, raw: LibraryShow) -> int | None:
        target = None
        progress = raw.get("progress")
        if isinstance(progress, dict) and progress.get("active_season") is not None:
            target = progress.get("active_season")
        current = self.state.session.view.get("current")
        if current and current.get("showId") == raw.get("id") and current.get("season") is not None:
            target = current.get("season")
        if target is None:
            return None
        try:
            return int(target)
        except (TypeError, ValueError):
            return None

    def request_show_ratings(self, show_id: str, preferred_season: int | None = None) -> None:
        if not self.preferences.features.get("online", True):
            return
        raw = self.state.catalog.shows.get(show_id)
        if not raw:
            return
        seasons = self.show_seasons(raw)
        if preferred_season is not None:
            try:
                season = int(preferred_season)
            except (TypeError, ValueError):
                season = None
            if season is not None and season in seasons:
                seasons.remove(season)
                seasons.insert(0, season)
        if not seasons:
            return
        try:
            self.tmdb.request_episode_ratings(raw, seasons)
        except (OSError, ValueError, TypeError, RuntimeError):
            self.window.logger.exception("episode ratings request failed")

    def request_current_episode_ratings(self, raw: PlayerState) -> None:
        if not self.preferences.features.get("online", True):
            return
        if not raw.get("running") or raw.get("idle"):
            self.state.session.rating_player_key = ""
            return
        path = str(raw.get("path") or "")
        key = normalize_key(path) if path else ""
        if not key or key == self.state.session.rating_player_key:
            return
        episode_match = self.state.catalog.playable.get(key)
        if not episode_match:
            return
        self.state.session.rating_player_key = key
        show = episode_match.get("show")
        episode = episode_match.get("episode") or {}
        if not isinstance(show, dict) or not show:
            return
        try:
            season = int(episode.get("season") or 0)
            self.tmdb.request_episode_ratings(show, [season], priority=True)
        except (OSError, ValueError, TypeError, RuntimeError):
            self.window.logger.exception("episode rating request failed")


class ReleaseCalendar(QObject):
    changed = Signal()
    _finished = Signal(object, object)

    def __init__(self, *, parent, location, catalog, tmdb, preferences, window: WindowContext):
        super().__init__(parent)
        self.location = location
        self.catalog = catalog
        self.tmdb = tmdb
        self.preferences = preferences
        self.window = window
        self._busy = False
        self._failures: dict[str, str] = {}
        self._finished.connect(self._receive)
        window.events.continue_shows_changed.connect(self._update)
        window.events.page_changed.connect(self._update)
        window.events.options_changed.connect(self._update)
        window.events.language_changed.connect(self.changed)

    def _shows(self):
        for key in self.preferences.following:
            raw = self.catalog.shows.get(key)
            if raw and raw["kind"] != "movie" and not raw.get("tmdb_ref", "").startswith("movie:"):
                yield key, str(self.tmdb.series_id(raw))

    @Property(bool, notify=changed)
    def busy(self):
        return self._busy

    @Property(QVARIANT_LIST, notify=changed)
    def rows(self):
        today = date.today().isoformat()
        cache = self.preferences.options.get("air_dates", {})
        result = []
        for key, series in self._shows():
            view = self.catalog.cards[key]
            entries = cache.get(series, {}).get("episodes", [])
            items = [episode for episode in entries if episode["day"] >= today]
            if not self.preferences.features["online"]:
                note = tr("Загрузка TMDB отключена")
            elif series == "0":
                note = tr("Проверьте совпадение в TMDB")
            elif series in self._failures:
                note = (
                    tr("Для календаря нужен токен TMDB.")
                    if self._failures[series] == "no_token"
                    else tr("TMDB недоступен")
                )
            elif not items and self._busy:
                note = tr("Обновление…")
            else:
                note = "" if items else tr("Дата пока неизвестна")
            items.sort(key=lambda episode: episode["day"])
            first = items[0] if items else dict(day="", label="")
            result.append(
                dict(
                    key=key,
                    title=view["displayTitle"],
                    poster=view["posterUrl"],
                    note=note,
                    episodes=items,
                    **first,
                )
            )
        return sorted(result, key=lambda row: (row["day"] or "z", row["title"]))

    def _update(self):
        if self.location.page == "calendar" and not self.window.lifetime.closing:
            self.refresh(False)

    @Slot(bool)
    def refresh(self, force):
        self.changed.emit()
        if self._busy or not self.preferences.features["online"] or self.window.lifetime.closing:
            return
        cache = self.preferences.options.get("air_dates", {})
        ids = {series for _, series in self._shows() if series != "0"}
        due = [
            series_id
            for series_id in ids
            if force
            or (
                series_id not in self._failures
                and time.time() - cache.get(series_id, {}).get("updated", 0) > 6 * 3600
            )
        ]
        if due:
            self._busy = True
            self.changed.emit()
            threading.Thread(target=self._load, args=(due,), name="release-calendar", daemon=True).start()

    def _load(self, ids):
        results, errors = {}, {}
        for series in ids:
            if self.window.lifetime.closing or not self.preferences.features["online"]:
                break
            try:
                episodes = self.tmdb.upcoming(int(series), date.today())
                results[series] = dict(episodes=episodes, updated=time.time())
            except ProviderError as exc:
                errors[series] = str(exc)
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                self.window.logger.exception("Invalid release schedule response")
                errors[series] = "network"
        if not self.window.lifetime.closing:
            self._finished.emit(results, errors)

    @Slot(object, object)
    def _receive(self, results, errors):
        if self.window.lifetime.closing:
            return
        for series in results:
            self._failures.pop(series, None)
        self._failures.update(errors)
        if results:
            cache = self.preferences.options.get("air_dates", {}) | results
            if not self.preferences.save("air_dates", cache):
                self._failures.update(dict.fromkeys(results, "storage"))
        self._busy = False
        self.changed.emit()
        self._update()
