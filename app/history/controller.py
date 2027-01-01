"""Ingest playback history and present reports."""

import sqlite3
import time
from dataclasses import dataclass

from desktop import CatalogState, ScanState, WindowContext
from i18n import tr
from journal import Journal
from library.presentation import CardPresenter
from library.scans import ScanController
from media import PlaybackLink, normalize_key
from personal import Preferences
from playback import PlayerState

@dataclass(eq=False)
class HistoryController:
    window: WindowContext
    cards: CardPresenter
    catalog: CatalogState
    journal: Journal
    preferences: Preferences
    scan_state: ScanState
    scans: ScanController

    def __post_init__(self) -> None:
        self.history_limit = 100
        self.ledger_poll = 0.0

    def observe(self, raw: PlayerState, episode_match: PlaybackLink | None) -> None:
        key = episode_match["show"]["id"] if episode_match else ""
        title = self.catalog.cards[key]["displayTitle"] if key in self.catalog.cards else ""
        try:
            if raw.get("watch_time"):
                # When watch_time.lua tracks playback, live polling only
                # closes an earlier session from a player without the script.
                if self.journal.finish_session():
                    self.window.events.activity_changed.emit()
            elif (self.preferences.features["record"] or self.preferences.features["progress"]) and self.journal.sample(
                    raw, episode_match, title):
                self.window.events.activity_changed.emit()
                self.scan_state.schedule(120)
        except sqlite3.Error:
            self.window.logger.exception("Cannot save session")
        now = time.monotonic()
        if self.catalog.snapshot is not None and now - self.ledger_poll >= 1.0:
            self.ledger_poll = now
            self.ingest()

    def resolve(self, key, event):
        episode_match = self.catalog.playable.get(key)
        if episode_match:
            show_id, label = episode_match["show"]["id"], episode_match["episode"]["label"]
        elif key in self.catalog.retained:
            show_id, label = self.catalog.retained[key]
        else:
            return None
        return {
            "series": show_id,
            "title": self.catalog.cards[show_id]["displayTitle"] if show_id in self.catalog.cards else "",
            "label": label,
        }

    def refresh(self) -> None:
        if self.journal.flush():
            self.window.events.activity_changed.emit()
        self.ingest()

    def finish_session(self) -> None:
        self.ingest(drain=True)
        self.journal.finish_session()

    def outro_source(self, raw: PlayerState) -> tuple[str, float, str | None]:
        # A poll can already have moved the sampler to the new file when play finishes.
        path = normalize_key(raw["path"])
        current = self.journal.current
        playback = current["playback"] if current and not raw.get("watch_time") and current["path"] == path else None
        return path, raw["duration"], playback

    def complete_outro(self, path: str, duration: float, playback: str | None) -> None:
        try:
            current = self.journal.current
            if current and current["playback"] == playback:
                self.journal.finish_session()
            self.journal.repository.complete_outro(path, duration, playback)
            self.window.events.activity_changed.emit()
        except sqlite3.Error:
            self.window.logger.exception("Cannot save outro completion")
            self.window.events.toast.emit(tr("Не удалось сохранить прогресс"), "error")

    def ingest(self, *, drain=False):
        if self.window.lifetime.closing or self.catalog.snapshot is None:
            return
        try:
            changed = self.journal.ingest_ledger(self.resolve,
                                                 record=bool(self.preferences.features.get("record", True)),
                                                 progress=bool(self.preferences.features.get("progress",
                                                                                             True)), drain=drain)
        except (OSError, sqlite3.Error):
            if drain:
                raise
            self.window.logger.exception("watch time ledger import failed")
            return
        if changed:
            self.window.events.activity_changed.emit()
            self.scan_state.schedule(120)

    @property
    def history(self):
        return self.journal.history(self.catalog.cards, self.history_limit, self.cards.display_episode,
                                    self.catalog.storage_revision)

    def more_history(self):
        self.history_limit += 100
        self.window.events.activity_changed.emit()

    def remove_history(self, key, series, all_days):
        try:
            removed = self.journal.remove_history(key, series, all_days)
        except sqlite3.Error:
            self.window.logger.exception("Cannot remove history")
            removed = False
        self.window.events.activity_changed.emit()
        if removed:
            self.scans.reload()
        else:
            self.window.events.toast.emit(tr("Не удалось удалить запись из истории"), "error")

    @property
    def statistics(self):
        return self.journal.stats(self.catalog.cards)

    @property
    def recorded_years(self):
        return self.journal.recorded_years()

    def annual_report(self, year):
        return self.journal.annual_report(self.catalog.cards, year)

    def mark_progress(self, key, path, season, is_watched):
        show = self.catalog.shows.get(key)
        if not show:
            return
        episodes = [
            episode for episode in show["episodes"]
            if (not path or path == episode["path"]) and (season < 0 or season == episode["season"])
        ]
        if not episodes:
            return
        try:
            self.journal.mark(episodes, is_watched)
        except sqlite3.Error as exc:
            self.window.events.toast.emit(str(exc), "error")
            return
        self.scans.reload()
        self.window.events.toast.emit(
            tr("Отмечено как просмотренное") if is_watched else tr("Прогресс сброшен"), "success")
