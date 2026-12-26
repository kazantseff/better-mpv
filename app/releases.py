"""Local opt-in release calendar. Cache dates by TMDB identity, never by display title."""

import threading
import time
from datetime import date

from PySide6.QtCore import Property, QObject, Signal, Slot

from desktop.events import QVARIANT_LIST
from desktop.state import WindowContext
from i18n import tr
from tmdb import ProviderError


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
