"""Validate and apply cumulative mpv events within the cursor transaction."""

import json
import math
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from history.dates import parse_day
from library.progress import completed_watch, end_threshold
from media import normalize_key

_SESSION_ID = re.compile(r"^[A-Za-z0-9_.-]{1,96}$")


def _finite(value, default=0.0):
    try:
        if value is None or isinstance(value, bool):
            return default
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if math.isfinite(number) else default


def _epoch(value, default):
    number = _finite(value, 0.0)
    if number < 946684800 or number > 4102444800:  # Accept dates from 2000 through 2100.
        return default
    return number


@dataclass(frozen=True)
class WatchEvent:
    session_id: str
    path: str
    series: str
    title: str
    label: str
    days: dict[str, float]
    started: float
    at: float
    position: float
    duration: float
    finished: bool


def _counters(event) -> tuple[str, str, dict[str, float]] | None:
    session_id = str(event.get("id") or "").strip()
    raw_path = str(event.get("path") or "").strip()
    if not _SESSION_ID.match(session_id) or not raw_path:
        return None
    days = event.get("days")
    if not isinstance(days, dict):
        return None
    clean_days = {}
    for day_text, value in list(days.items())[:32]:
        if parse_day(day_text) is None:
            continue
        seconds = _finite(value)
        if seconds <= 0:
            continue
        clean_days[day_text] = min(seconds, 86400.0)
    if not clean_days or sum(clean_days.values()) < 1.0:
        return None
    return session_id, raw_path, clean_days


def _parse(event, counters, resolve, moved_paths, threshold, now):
    session_id, raw_path, clean_days = counters
    path_key = normalize_key(raw_path)
    path_key = moved_paths.get(path_key, path_key)
    info = resolve(path_key, event)
    if not isinstance(info, dict):
        return None
    at = _epoch(event.get("at"), now)
    started = _epoch(event.get("started"), at)
    position = max(0.0, _finite(event.get("position")))
    duration = max(0.0, _finite(event.get("duration")))
    eof = event.get("eof") is True
    if "eof" not in event and event.get("finished") is True:
        # Legacy Lua combines actual EOF and a five-second estimate. If the
        # estimate explains the flag, defer to the configured threshold.
        eof = not completed_watch(position, duration, 5.0)
    return WatchEvent(
        session_id,
        path_key,
        str(info.get("series") or ""),
        str(info.get("title") or ""),
        str(info.get("label") or ""),
        clean_days,
        started,
        at,
        position,
        duration,
        bool(eof) or completed_watch(position, duration, threshold),
    )


def _recordable_days(db, session_id, days, record):
    """Lua reports cumulative counters, including when recording was off.

    Store only a counter boundary per playback day. Replayed events up to
    that boundary cannot restore skipped time or mark a session complete.
    """
    result = {}
    for day, total in days.items():
        source_id = f"lua:{session_id}|{day}"
        if not record:
            db.execute(
                """
                INSERT INTO recording_offsets VALUES (?, ?, coalesce(
                    (SELECT seconds FROM sessions WHERE source_id=?), 0))
                ON CONFLICT(source_id) DO UPDATE SET
                    excluded_through=excluded.excluded_through, credited=excluded.credited
                WHERE excluded.excluded_through > recording_offsets.excluded_through
            """,
                (source_id, total, source_id),
            )
            continue
        boundary = db.execute(
            "SELECT excluded_through, credited FROM recording_offsets WHERE source_id=?", (source_id,)
        ).fetchone()
        if boundary:
            skipped, prior = boundary
            if total <= skipped:
                continue
            total = prior + total - skipped
        result[day] = total
    return result


def _segment_start(started, day):
    if day == datetime.fromtimestamp(started).date().isoformat():
        return started
    try:
        return datetime.fromisoformat(day).timestamp()
    except (ValueError, OSError, OverflowError):
        return started


def _store_segments(db, event, days):
    before = db.total_changes
    for day, seconds in days.items():
        source_id = f"lua:{event.session_id}|{day}"
        if db.execute("SELECT 1 FROM removed_sessions WHERE source_id=?", (source_id,)).fetchone():
            continue
        db.execute(
            """
            INSERT INTO sessions(path, series, title, label, started, seconds, day, finished, source_id)
            VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(source_id) DO UPDATE SET
                seconds=max(sessions.seconds, excluded.seconds),
                finished=max(sessions.finished, excluded.finished),
                path=excluded.path, series=excluded.series, title=excluded.title, label=excluded.label
            WHERE excluded.seconds > sessions.seconds + 0.000001 OR excluded.finished > sessions.finished
        """,
            (
                event.path,
                event.series,
                event.title,
                event.label,
                _segment_start(event.started, day),
                seconds,
                day,
                event.finished,
                source_id,
            ),
        )
    if days and event.finished:
        db.execute(
            "UPDATE sessions SET finished=1 WHERE finished=0 AND playback_id=?", (f"lua:{event.session_id}",)
        )
    return db.total_changes > before


def _store_progress(db, event):
    cursor = db.execute(
        """INSERT INTO progress VALUES (?,?,?,?,?)
           ON CONFLICT(path) DO UPDATE SET updated=excluded.updated, position=excluded.position,
           duration=excluded.duration, finished=excluded.finished
           WHERE progress.updated < excluded.updated OR (
               progress.updated = excluded.updated AND (
                   progress.position != excluded.position OR
                   progress.duration != excluded.duration OR
                   progress.finished != excluded.finished))""",
        (event.path, event.at, event.position, event.duration, event.finished),
    )
    return cursor.rowcount > 0


def _before_switch(raw, totals, record_since):
    """Exclude the mixed second because Lua timestamps have one-second precision."""
    points = raw.get("checkpoints")
    excluded: dict[str, float] = {}
    if not record_since or not isinstance(points, list):
        return excluded
    for point in points[-60:]:
        if not isinstance(point, list) or len(point) != 3:
            continue
        stamp, day, value = point
        if not isinstance(day, str) or day not in totals or not 0 < _finite(stamp) <= record_since:
            continue
        seconds = _finite(value)
        if 0 < seconds <= totals[day]:
            excluded[day] = max(seconds, excluded.get(day, 0))
    return excluded


def apply_events(db, events, resolve, record, progress, moved_paths, settings, record_since=0):
    now = time.time()
    cleared = dict(db.execute("SELECT id, cleared FROM cleared_movies"))
    threshold = end_threshold(settings)
    changed = False
    for raw in events:
        counters = _counters(raw)
        if counters is None:
            continue
        session_id, _, totals = counters
        # A file may join the library after this import. Save only opaque
        # session/day offsets for excluded time, even before path resolution.
        excluded = _before_switch(raw, totals, record_since) if record else totals
        if excluded:
            _recordable_days(db, session_id, excluded, False)
        if not record and not progress:
            continue
        event = _parse(raw, counters, resolve, moved_paths, threshold, now)
        if event is None or event.started <= cleared.get(event.series, 0):
            continue
        if record:
            days = _recordable_days(db, event.session_id, event.days, True)
            if days:
                changed |= _store_segments(db, event, days)
        if progress:
            changed |= _store_progress(db, event)
    return changed


def _batches(handle, offset, size, limit, drain):
    # Snapshot the file length so an active player cannot keep a toggle waiting.
    while offset < size:
        handle.seek(offset)
        chunk = handle.read(min(limit, size - offset))
        boundary = chunk.rfind(b"\n")
        if boundary < 0:
            # Skip an oversized invalid line only after its terminator arrives.
            while handle.tell() < size and chunk:
                chunk = handle.readline(min(limit, size - handle.tell()))
                if chunk.endswith(b"\n"):
                    break
            if not chunk.endswith(b"\n"):
                return
            offset = handle.tell()
            yield offset, b"", b"\n"
        else:
            complete = chunk[: boundary + 1]
            offset += len(complete)
            yield offset, complete, complete[-64:]
        if not drain:
            return


def _decode_events(complete):
    for line in complete.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line.decode("utf-8-sig", "replace"))
        except (ValueError, RecursionError):
            continue
        if isinstance(event, dict):
            yield event


def ingest_ledger(journal, resolve, record=True, progress=True, limit_bytes=2_000_000, *, drain=False):
    """Import new events from the mpv watch_time.lua JSONL ledger.

    Events contain cumulative seconds per local day for each playback session,
    so importing is idempotent (replayed lines never double-count).  The read
    offset is committed together with the imported rows.
    """
    path = Path(journal.ledger_path)
    key = str(path)
    try:
        handle = open(path, "rb")
    except FileNotFoundError:
        return False
    except OSError:
        if drain:
            raise
        return False
    try:
        with handle:
            stat = os.fstat(handle.fileno())
            with journal.db() as db:
                row = db.execute("SELECT offset, ino, tail FROM ledger_state WHERE path=?", (key,)).fetchone()
                offset = int(row[0] or 0) if row else 0
                old_ino = int(row[1] or 0) if row else 0
                tail = bytes(row[2] or b"") if row else b""
                ino = int(getattr(stat, "st_ino", 0) or 0)
                if offset < 0 or offset > stat.st_size or (old_ino and ino and old_ino != ino):
                    offset = 0
                if offset > 0 and tail:
                    if offset < len(tail):
                        offset = 0
                    else:
                        handle.seek(offset - len(tail))
                        if handle.read(len(tail)) != tail:
                            offset = 0  # File was rewritten or truncated.
                changed = False
                for new_offset, complete, tail in _batches(
                    handle, offset, stat.st_size, max(1, int(limit_bytes)), drain
                ):
                    changed |= journal._apply_ledger_events(
                        db, _decode_events(complete), resolve, record, progress
                    )
                    db.execute(
                        "INSERT OR REPLACE INTO ledger_state (path, offset, size, mtime, ino, tail) "
                        "VALUES (?,?,?,?,?,?)",
                        (key, new_offset, int(stat.st_size), float(stat.st_mtime), ino, tail),
                    )
                return changed
    except OSError:
        if drain:
            raise
        return False
