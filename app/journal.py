"""Coordinate playback samples, mpv imports and history operations."""

from pathlib import Path

from history.ledger import apply_events, ingest_ledger
from history.repository import HistoryRepository
from history.sampling import SessionSampler
from history.statistics import SessionReports


class Journal:
    def __init__(self, directory, ledger_path=None, settings=None):
        self.repository = HistoryRepository(directory)
        self.settings = settings if settings is not None else {}
        self.ledger_path = (
            Path(ledger_path)
            if ledger_path is not None
            else self.repository.path.parent.parent / "watch_time.jsonl"
        )
        self.sampler = SessionSampler(self.settings, self.repository.save_session)
        self.reports = SessionReports(self.repository.db)

    @property
    def options(self):
        return self.repository.options

    @property
    def current(self):
        return self.sampler.current

    def db(self):
        return self.repository.db()

    def sample(self, raw, episode_match, title, now=None):
        return self.sampler.sample(raw, episode_match, title, now)

    def flush(self):
        return self.sampler.flush()

    def finish_session(self):
        return self.sampler.finish()

    def remove_history(self, key, series, all_days):
        removed = self.repository.remove_history(key, series, all_days)
        if removed is None:
            return False
        if self.current and self.current["id"] in removed:
            # A later sample must never rewrite an erased row.
            self.sampler.reset()
        return True

    def ingest_ledger(self, resolve, record=True, progress=True, limit_bytes=2_000_000, *, drain=False):
        return ingest_ledger(
            self.ledger_path,
            self.repository.db,
            self.apply_ledger_events,
            resolve,
            record,
            progress,
            limit_bytes,
            drain=drain,
        )

    def apply_ledger_events(self, db, events, resolve, record, progress):
        return apply_events(
            db,
            events,
            resolve,
            record,
            progress,
            self.repository.moved_paths,
            self.settings,
            self.options.get("record_since", 0),
        )

    def history(self, views, limit, episode_display=None, revision=None):
        return self.reports.history(views, limit, episode_display, revision)

    def recorded_years(self):
        return self.reports.recorded_years()

    def annual_report(self, views, year):
        return self.reports.annual_report(views, year)

    def stats(self, views, today=None):
        return self.reports.stats(views, today)

    def save(self, name, value):
        return self.repository.save(name, value)

    def play_counts(self):
        return self.repository.play_counts()

    def library_extras(self):
        return self.repository.library_extras()

    def rate(self, key, score):
        return self.repository.rate(key, score)

    def save_entry(self, key, kind, title, watch_count, score, tmdb_ref=""):
        return self.repository.save_entry(key, kind, title, watch_count, score, tmdb_ref)

    def mark(self, episodes, is_watched):
        return self.repository.mark(episodes, is_watched)
