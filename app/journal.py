"""Sample playback and coordinate ledger imports and history operations."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple, TypedDict

from history.ledger import apply_events, ingest_ledger
from history.repository import HistoryRepository
from history.statistics import SessionReports
from library.progress import completed_watch, end_threshold
from media import normalize_key


class Observation(NamedTuple):
    clock: float
    position: float
    paused: bool


class LiveSession(TypedDict):
    id: int | None
    path: str
    series: str
    title: str
    playback: str
    source_id: str
    label: str
    started: float
    seconds: float
    day: str
    finished: bool
    saved: float
    position: float
    duration: float
    updated: float


class SessionSampler:
    def __init__(self, settings: dict[str, Any], persist: Callable[[LiveSession], int | None]):
        self.settings = settings
        self.persist = persist
        self.current: LiveSession | None = None
        self.last: Observation | None = None

    def reset(self) -> None:
        self.current = None
        self.last = None

    def finish(self) -> bool:
        changed = self.flush()
        self.reset()
        return changed

    def sample(self, raw, episode_match, title, now=None):
        """Credit wall time only for consecutive moving, unpaused samples."""
        now = time.monotonic() if now is None else now
        day = date.today().isoformat()
        active = episode_match and raw.get("connected") and not raw.get("idle")
        path = normalize_key(raw["path"]) if active else ""
        position = raw.get("position", 0)
        changed = False
        playback = None
        if self.current and (self.current["path"] != path or self.current["day"] != day):
            if self.current["path"] == path:
                playback = self.current["playback"]
            changed = self.flush()
            self.reset()
        if not active:
            return changed
        if not self.current:
            playback = playback or uuid.uuid4().hex
            self.current = LiveSession(
                path=path,
                series=episode_match["show"]["id"],
                title=title,
                playback=playback,
                source_id=f"local:{playback}|{day}",
                label=episode_match["episode"]["label"],
                started=time.time(),
                seconds=0.0,
                day=day,
                finished=False,
                id=None,
                saved=0.0,
                position=position,
                duration=raw.get("duration", 0),
                updated=0.0,
            )
        session = self.current
        if self.last and self.last.position == position and self.last.paused == raw.get("paused"):
            return changed
        if self.last and not self.last.paused and not raw.get("paused"):
            delta = now - self.last.clock
            if 0 < delta <= 2 and 0 < position - self.last.position <= 4 * delta + 0.3:
                session["seconds"] += delta
                session["position"] = position
                session["duration"] = raw.get("duration", 0)
                session["updated"] = time.time()
                session["finished"] = completed_watch(
                    position, session["duration"], end_threshold(self.settings)
                )
        if session["seconds"] == 0:
            session["started"] = time.time()
        self.last = Observation(now, position, bool(raw.get("paused")))
        if session["seconds"] - session["saved"] >= 10 or raw.get("paused"):
            changed = self.flush() or changed
        return changed

    def flush(self):
        session = self.current
        if not session or session["seconds"] < 1 or session["seconds"] == session["saved"]:
            return False
        session_id = self.persist(session)
        session["id"] = session_id
        session["saved"] = session["seconds"]
        return True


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
