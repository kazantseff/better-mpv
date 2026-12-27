"""Coordinate metadata requests for the selected title, player and release calendar."""

import os
import threading
import time
from dataclasses import dataclass
from datetime import date

from PySide6.QtCore import Property, QObject, Signal, Slot

from desktop import QVARIANT_LIST, ViewState, WindowContext
from i18n import tr
from library import LibraryShow
from media import normalize_key
from personal import Preferences
from playback import PlayerState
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
        if (kind not in ("movie", "series", "anime") or not 2 <= len(query) <= 200
                or not self.preferences.features["online"] or os.path.isabs(query) or "\\" in query):
            return 0

        epoch = self.tmdb.cache_epoch

        def cancelled():
            return self.window.lifetime.closing or seq != self.suggestion_seq or epoch != self.tmdb.cache_epoch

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

    def _ratings(self, show: LibraryShow, seasons: list[int], *, priority: bool = False) -> None:
        if not seasons or not self.preferences.features.get("online", True):
            return
        try:
            self.tmdb.request_episode_ratings(show, seasons, priority=priority)
        except (OSError, ValueError, TypeError, RuntimeError):
            self.window.logger.exception("episode ratings request failed")

    def request_season_ratings(self, season: int) -> None:
        show = self.state.catalog.shows.get(self.state.location.selected_id)
        if show:
            try:
                number = int(season)
            except (TypeError, ValueError):
                return
            self._ratings(show, [number], priority=True)

    @staticmethod
    def show_seasons(raw: LibraryShow) -> list[int]:
        for rows in (raw.get("episodes"), raw.get("seasons")):
            seasons: dict[int, None] = {}
            for row in rows or []:
                if isinstance(row, dict):
                    try:
                        seasons[int(row.get("season") or 0)] = None
                    except (TypeError, ValueError):
                        continue
            if seasons:
                return list(seasons)
        return []

    def request_show_ratings(self, show: LibraryShow) -> None:
        if not self.preferences.features.get("online", True):
            return
        seasons = self.show_seasons(show)
        current = self.state.session.view.get("current")
        progress = show.get("progress")
        target = progress.get("active_season") if isinstance(progress, dict) else None
        if current and current.get("showId") == show.get("id") and current.get("season") is not None:
            target = current["season"]
        if target is not None:
            try:
                preferred = int(target)
                seasons.remove(preferred)
                seasons.insert(0, preferred)
            except (TypeError, ValueError):
                pass
        self._ratings(show, seasons)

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
        except (TypeError, ValueError):
            self.window.logger.exception("episode rating request failed")
            return
        self._ratings(show, [season], priority=True)

class ReleaseCalendar(QObject):
    # Refresh cached absolute numbers and labels that treated every TV group as a season.
    LABEL_VERSION = 3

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
                note = (tr("Для календаря нужен токен TMDB.")
                        if self._failures[series] == "no_token" else tr("TMDB недоступен"))
            elif not items and self._busy:
                note = tr("Обновление…")
            else:
                note = "" if items else tr("Дата пока неизвестна")
            items.sort(key=lambda episode: episode["day"])
            first = items[0] if items else dict(day="", label="")
            result.append(
                dict(key=key, title=view["displayTitle"], poster=view["posterUrl"], note=note, episodes=items, **first))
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
            series_id for series_id in ids if force or (series_id not in self._failures and (
                cache.get(series_id, {}).get("label_version") != self.LABEL_VERSION
                or time.time() - cache[series_id].get("updated", 0) > 6 * 3600))
        ]
        if due:
            self._busy = True
            self.changed.emit()
            self._epoch = self.tmdb.cache_epoch
            threading.Thread(target=self._load, args=(due, ), name="release-calendar", daemon=True).start()

    def _load(self, ids):
        results, errors = {}, {}
        for series in ids:
            if self.window.lifetime.closing or self._epoch != self.tmdb.cache_epoch:
                break
            try:
                episodes = self.tmdb.upcoming(int(series), date.today())
                results[series] = dict(episodes=episodes, updated=time.time(), label_version=self.LABEL_VERSION)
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
        if self._epoch != self.tmdb.cache_epoch:
            results, errors = {}, {}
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
