"""Local opt-in release calendar. Cache dates by TMDB identity, never by display title."""

import threading
import time
from datetime import date

from PySide6.QtCore import Property, QObject, Signal, Slot

from i18n import tr
from tmdb import ProviderError


class ReleaseCalendar(QObject):
    changed = Signal()
    _finished = Signal(object, object)

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self._busy = False
        self._failures = {}
        self._finished.connect(self._receive)
        app.continueShowsChanged.connect(self._update)
        app.pageChanged.connect(self._update)
        app.optionsChanged.connect(self._update)
        app.languageChanged.connect(self.changed)

    def _shows(self):
        for key in self.app.following:
            raw = self.app._built_by_id.get(key)
            if raw and raw["kind"] != "movie" and not raw.get("tmdb_ref", "").startswith("movie:"):
                yield key, str(self.app.tmdb.series_id(raw))

    @Property(bool, notify=changed)
    def busy(self):
        return self._busy

    @Property("QVariantList", notify=changed)
    def rows(self):
        today = date.today().isoformat()
        cache = self.app.journal.options.get("air_dates", {})
        result = []
        for key, series in self._shows():
            view = self.app._by_id[key]
            entries = cache.get(series, {}).get("episodes", [])
            items = [ep for ep in entries if ep["day"] >= today]
            if not self.app.features["online"]:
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
            items.sort(key=lambda ep: ep["day"])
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
        if self.app.page == "calendar" and not self.app._closing:
            self.refresh(False)

    @Slot(bool)
    def refresh(self, force):
        self.changed.emit()
        if self._busy or not self.app.features["online"] or self.app._closing:
            return
        cache = self.app.journal.options.get("air_dates", {})
        ids = {series for _, series in self._shows() if series != "0"}
        due = [
            s
            for s in ids
            if force
            or (s not in self._failures and time.time() - cache.get(s, {}).get("updated", 0) > 6 * 3600)
        ]
        if due:
            self._busy = True
            self.changed.emit()
            threading.Thread(target=self._load, args=(due,), name="release-calendar", daemon=True).start()

    def _load(self, ids):
        results, errors = {}, {}
        for series in ids:
            if self.app._closing or not self.app.features["online"]:
                break
            try:
                episodes = self.app.tmdb.upcoming(int(series), date.today())
                results[series] = dict(episodes=episodes, updated=time.time())
            except ProviderError as exc:
                errors[series] = str(exc)
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                self.app.logger.exception("Invalid release schedule response")
                errors[series] = "network"
        if not self.app._closing:
            self._finished.emit(results, errors)

    @Slot(object, object)
    def _receive(self, results, errors):
        if self.app._closing:
            return
        for series in results:
            self._failures.pop(series, None)
        self._failures.update(errors)
        if results:
            cache = self.app.journal.options.get("air_dates", {}) | results
            if not self.app._save("air_dates", cache):
                self._failures.update(dict.fromkeys(results, "storage"))
        self._busy = False
        self.changed.emit()
        self._update()
