"""Coordinate live samples, cumulative mpv imports and history operations."""

import time
import uuid
from datetime import date

from history.dates import parse_day
from history.ledger import apply_events, ingest_ledger
from history.repository import HistoryRepository
from library.progress import completed_watch, end_threshold
from media import normalize_key


def track_key(track):
    return [str(track.get(k) or "").strip().casefold() for k in ("lang", "title", "codec")] + [
        bool(track.get("forced")),
        bool(track.get("external")),
    ]


def preference(raw, kind):
    selected = raw.get("aid" if kind == "audio" else "sid")
    if kind == "sub" and selected in ("no", False, None):
        return {"id": "no"}
    for t in raw.get("tracks", []):
        if t["type"] == kind and t["id"] == selected:
            return {"id": selected, "key": track_key(t)}


def match_track(tracks, kind, pref):
    if pref.get("id") == "no":
        return "no"
    key = pref["key"]
    candidates = [t for t in tracks if t["type"] == kind]
    exact = [t for t in candidates if track_key(t) == key]
    if exact:
        return next((t["id"] for t in exact if t["id"] == pref["id"]), exact[0]["id"])
    # Avoid silently switching dubs when more than one has the same language.
    for field in (1, 0):
        hits = [
            t
            for t in candidates
            if key[field] and track_key(t)[field] == key[field] and track_key(t)[3] == key[3]
        ]
        if len(hits) == 1:
            return hits[0]["id"]


class Journal(HistoryRepository):
    def __init__(self, directory, ledger_path=None, settings=None):
        super().__init__(directory, ledger_path, settings)
        self.current = None
        self.last = None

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
            self.current = self.last = None
        if not active:
            return changed
        if not self.current:
            playback = playback or uuid.uuid4().hex
            self.current = dict(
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
            )
        session = self.current
        if self.last and self.last[1] == position and self.last[2] == raw.get("paused"):
            return changed
        if self.last and not self.last[2] and not raw.get("paused"):
            delta = now - self.last[0]
            if 0 < delta <= 2 and 0 < position - self.last[1] <= 4 * delta + 0.3:
                session["seconds"] += delta
                session.update(position=position, duration=raw.get("duration", 0), updated=time.time())
                session["finished"] = completed_watch(
                    position, session["duration"], end_threshold(self.settings)
                )
        if session["seconds"] == 0:
            session["started"] = time.time()
        self.last = now, position, raw.get("paused")
        if session["seconds"] - session["saved"] >= 10 or raw.get("paused"):
            changed = self.flush() or changed
        return changed

    def flush(self):
        session = self.current
        if not session or session["seconds"] < 1 or session["seconds"] == session["saved"]:
            return False
        with self.db() as db:
            flags = self.options.get("features", {})
            session_id = session["id"]
            if flags.get("record", True):
                row = db.execute(
                    """INSERT OR REPLACE INTO sessions
                    (id, path, series, title, label, started, seconds, day, finished, source_id)
                    VALUES (:id,:path,:series,:title,:label,:started,:seconds,:day,:finished,:source_id)""",
                    session,
                )
                session_id = row.lastrowid
            if flags.get("progress", True):
                db.execute(
                    """INSERT INTO progress VALUES (:path,:updated,:position,:duration,:finished)
                    ON CONFLICT(path) DO UPDATE SET updated=excluded.updated, position=excluded.position,
                    duration=excluded.duration, finished=excluded.finished WHERE updated < excluded.updated""",
                    session,
                )
        session.update(id=session_id, saved=session["seconds"])
        return True

    def ingest_ledger(self, resolve, record=True, progress=True, limit_bytes=2_000_000, *, drain=False):
        return ingest_ledger(self, resolve, record, progress, limit_bytes, drain=drain)

    def _apply_ledger_events(self, db, events, resolve, record, progress):
        return apply_events(
            db,
            events,
            resolve,
            record,
            progress,
            self.moved_paths,
            self.settings,
            self.options.get("record_since", 0),
        )

    def remove_history(self, key, series, all_days):
        """Delete a displayed file/day or the recorded title, including off-screen days."""
        day, _, path = key.partition("|")
        if not path or not parse_day(day):
            return False
        with self.db() as db:
            db.create_function("file_key", 1, normalize_key)
            db.execute("BEGIN IMMEDIATE")
            # Recheck the selected row in case the library changed during confirmation.
            if not db.execute(
                """SELECT 1 FROM sessions WHERE day=? AND file_key(path)=?
                                 AND coalesce(series,'')=?""",
                (day, path, series),
            ).fetchone():
                return False
            args: tuple[str, ...]
            if all_days and series:
                where, args = "series=?", (series,)
            elif all_days:
                where, args = "file_key(path)=? AND coalesce(series,'')=''", (path,)
            else:
                where, args = "day=? AND file_key(path)=?", (day, path)
            # The external ledger can be rotated or replayed. Keep only the IDs
            # of erased daily segments so later watches of the same file still count.
            db.execute(
                f"""INSERT OR IGNORE INTO removed_sessions
                           SELECT source_id FROM sessions WHERE {where} AND source_id LIKE 'lua:%'""",
                args,
            )
            removed = db.execute(f"DELETE FROM sessions WHERE {where} RETURNING id", args).fetchall()
        if self.current and (self.current["id"],) in removed:
            # Start a new sample instead of rewriting the erased cumulative row.
            self.current = self.last = None
        return True

    def history(self, views, limit, episode_display=None, revision=None):
        return self.reports.history(views, limit, episode_display, revision)

    def recorded_years(self):
        return self.reports.recorded_years()

    def annual_report(self, views, year):
        return self.reports.annual_report(views, year)

    def stats(self, views, today=None):
        return self.reports.stats(views, today)
