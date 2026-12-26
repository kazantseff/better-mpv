"""Local viewing sessions and library preferences, separate from mpv's files."""
from i18n import ENGLISH, tr
from collections import Counter
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid

from media import normalize_key
from library.progress import completed_watch, end_threshold

_SESSION_ID = re.compile(r"^[A-Za-z0-9_.-]{1,96}$")


def elapsed(seconds):
    hours, minutes = divmod(int(seconds) // 60, 60)
    if hours:
        return tr('{} ч {:02} мин').format(hours, minutes)
    return tr('{} мин').format(minutes) if minutes else tr('{} с').format(int(seconds))


def _history_duration(seconds):
    # Keep short plays visible even when the daily total exceeds a minute.
    whole = int(seconds)
    if whole < 1:
        return tr("меньше секунды")
    rest = whole % 60
    if whole < 60 or not rest:
        return elapsed(whole)
    return f"{elapsed(whole)} {elapsed(rest)}"


def _finite(value, default=0.0):
    try:
        if value is None or isinstance(value, bool):
            return default
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return number if number == number and abs(number) != float("inf") else default


def _parse_day(value):
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _epoch(value, default):
    number = _finite(value, 0.0)
    if number < 946684800 or number > 4102444800:  # разумные даты 2000–2100
        return default
    return number


def track_key(track):
    return [str(track.get(k) or "").strip().casefold() for k in ("lang", "title", "codec")] + [
        bool(track.get("forced")), bool(track.get("external"))]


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
        hits = [t for t in candidates if key[field] and track_key(t)[field] == key[field]
                and track_key(t)[3] == key[3]]
        if len(hits) == 1:
            return hits[0]["id"]


class Journal:
    def __init__(self, directory, ledger_path=None, settings=None):
        self.settings = settings if settings is not None else {}
        self.path = Path(directory) / "viewing.sqlite3"
        self.ledger_path = (Path(ledger_path) if ledger_path is not None
                            else self.path.parent.parent / "watch_time.jsonl")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS fingerprints (
                    path TEXT PRIMARY KEY, size INTEGER, stamp INTEGER, digest TEXT,
                    title_id TEXT, kind TEXT, folder TEXT);
                CREATE TABLE IF NOT EXISTS moved_paths (path TEXT PRIMARY KEY, target TEXT);
                CREATE TABLE IF NOT EXISTS original_titles (id TEXT PRIMARY KEY, folder TEXT);
                CREATE TABLE IF NOT EXISTS discovered (path TEXT PRIMARY KEY, added REAL);
                CREATE TABLE IF NOT EXISTS retained_movies (
                    id TEXT PRIMARY KEY, path TEXT NOT NULL, root TEXT NOT NULL, added REAL);
                CREATE TABLE IF NOT EXISTS retained_series (
                    id TEXT PRIMARY KEY, path TEXT NOT NULL, root TEXT NOT NULL, added REAL,
                    kind TEXT NOT NULL, episodes TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS cleared_movies (id TEXT PRIMARY KEY, cleared REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS options (name TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS library_entries (
                    id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL,
                    added REAL NOT NULL, watched INTEGER NOT NULL, tmdb_ref TEXT NOT NULL DEFAULT '',
                    UNIQUE(kind, title COLLATE NOCASE));
                CREATE TABLE IF NOT EXISTS personal_ratings (
                    id TEXT PRIMARY KEY, score INTEGER NOT NULL CHECK(score BETWEEN 1 AND 10),
                    updated REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS progress (path TEXT PRIMARY KEY, updated REAL,
                    position REAL, duration REAL, finished INT);
                CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY, path TEXT, series TEXT,
                    title TEXT, label TEXT, started REAL, seconds REAL, day TEXT, finished INT,
                    source_id TEXT);
                CREATE INDEX IF NOT EXISTS calendar ON sessions(day);
                CREATE TABLE IF NOT EXISTS recording_offsets (
                    source_id TEXT PRIMARY KEY, excluded_through REAL NOT NULL, credited REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS removed_sessions (source_id TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS ledger_state (path TEXT PRIMARY KEY, offset INTEGER,
                    size INTEGER, mtime REAL, ino INTEGER, tail BLOB);
            """)
            if "tmdb_ref" not in {row[1] for row in db.execute("PRAGMA table_info(library_entries)")}:
                db.execute("ALTER TABLE library_entries ADD COLUMN tmdb_ref TEXT NOT NULL DEFAULT ''")
            columns = {row[1] for row in db.execute("PRAGMA table_info(sessions)")}
            if "source_id" not in columns:
                db.execute("ALTER TABLE sessions ADD COLUMN source_id TEXT")
            # A generated column covers existing databases and both recording paths.
            # SQLite stores the generated keys in the index, including pre-migration rows.
            if "playback_id" not in {row[1] for row in db.execute("PRAGMA table_xinfo(sessions)")}:
                db.execute("""ALTER TABLE sessions ADD COLUMN playback_id TEXT AS (
                    CASE WHEN instr(source_id, '|') > 0
                    THEN substr(source_id, 1, instr(source_id, '|') - 1) END) VIRTUAL""")
            db.execute("CREATE INDEX IF NOT EXISTS sessions_playback ON sessions(playback_id)")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS sessions_source ON sessions(source_id)")
            db.execute("CREATE INDEX IF NOT EXISTS completed_sessions ON sessions(path, source_id) "
                       "WHERE finished=1 AND seconds>0")
            ledger_columns = {row[1] for row in db.execute("PRAGMA table_info(ledger_state)")}
            if "tail" not in ledger_columns:
                db.execute("ALTER TABLE ledger_state ADD COLUMN tail BLOB")
            self.options = {k: json.loads(v) for k, v in db.execute("SELECT * FROM options")}
        self.moved_paths = {}
        self.original_titles = {}
        self.current = None
        self.last = None

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            yield db

    def save(self, name, value):
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO options VALUES (?,?)", (name, json.dumps(value)))
        self.options[name] = value

    @staticmethod
    def _save_card(db, show, prior, moved=None):
        added = show.get("added", prior[3] if prior else 0)
        row = (show["id"], show["show_dir"], show["root"], added)
        if show["kind"] == "movie":
            if row != prior:
                db.execute("INSERT OR REPLACE INTO retained_movies VALUES (?,?,?,?)", row)
            return
        # A series can disappear or return one season at a time.
        saved = json.loads(prior[5]) if prior and prior[4] == show["kind"] else {}
        absent = {normalize_key(path): (path, stamp) for path, stamp in saved.items()
                  if normalize_key(path) not in (moved or {})}
        paths = {}
        for ep in show["episodes"]:
            path = ep["path"]
            _, stamp = absent.pop(normalize_key(path), (path, 0))
            paths[path] = ep.get("added", stamp)
        paths.update(absent.values())
        row += (show["kind"], json.dumps(paths))
        if row != prior:
            db.execute("INSERT OR REPLACE INTO retained_series VALUES (?,?,?,?,?,?)", row)
        return dict(absent.values())

    def sync_titles(self, shows):
        """Remember files on disk and return missing movies and episodes."""
        missing = []
        with self.db() as db:
            movies = {row[0]: row for row in db.execute("SELECT * FROM retained_movies")}
            series = {row[0]: row for row in db.execute("SELECT * FROM retained_series")}
            for show in shows:
                saved = movies if show["kind"] == "movie" else series
                absent = self._save_card(db, show, saved.pop(show["id"], None), self.moved_paths)
                if absent:
                    missing.append((show["id"], show["show_dir"], show["root"], show.get("added", 0), show["kind"], absent))
        missing.extend((*row, "movie", None) for row in movies.values())
        missing.extend((*row[:5], json.loads(row[5])) for row in series.values())
        return missing

    def retain_title(self, show):
        """Ensure the card and per-episode resume data are durable before Storage deletes files."""
        table = "retained_movies" if show["kind"] == "movie" else "retained_series"
        with self.db() as db:
            prior = db.execute(f"SELECT * FROM {table} WHERE id=?", (show["id"],)).fetchone()
            self._save_card(db, show, prior)
            for episode in show["episodes"]:
                p = episode.get("progress")
                if p:
                    self._save_progress(db, normalize_key(episode["path"]), p)

    @staticmethod
    def _save_progress(db, path, p):
        db.execute("""
            INSERT INTO progress VALUES (?,?,?,?,?)
            ON CONFLICT(path) DO UPDATE SET updated=excluded.updated,
                position=excluded.position, duration=excluded.duration, finished=excluded.finished
            WHERE progress.updated < excluded.updated
        """, (path, p["updated"], p["position"], p["duration"], p["finished"]))

    def _remove_title_options(self, db, keys):
        updates = {}
        for name in ("matches", "following"):
            before = self.options.get(name, {})
            if before.keys() & keys:
                updates[name] = {k: v for k, v in before.items() if k not in keys}
                db.execute("INSERT OR REPLACE INTO options VALUES (?,?)", (name, json.dumps(updates[name])))
        return updates

    def remove_titles(self, keys, erase):
        groups = self.options.get("collections", {})
        remaining = {name: [key for key in members if key not in keys] for name, members in groups.items()}
        with self.db() as db:
            updates = self._remove_title_options(db, set(keys))
            now = time.time()
            for key in keys:
                row = db.execute("DELETE FROM retained_movies WHERE id=? RETURNING path, NULL", (key,)).fetchone()
                if not row:
                    row = db.execute("DELETE FROM retained_series WHERE id=? RETURNING path, episodes", (key,)).fetchone()
                if not row:
                    raise ValueError(tr("Обновите библиотеку и повторите попытку"))
                db.execute("DELETE FROM original_titles WHERE id=?", (key,))
                db.execute("DELETE FROM moved_paths WHERE target IN (SELECT path FROM fingerprints WHERE title_id=?)", (key,))
                db.execute("DELETE FROM fingerprints WHERE title_id=?", (key,))
                if erase:
                    paths = json.loads(row[1]) if row[1] else [row[0]]
                    if row[1]:
                        db.execute("DELETE FROM sessions WHERE series=?", (key,))
                    else:
                        db.execute("DELETE FROM sessions WHERE series=? OR path=?", (key, normalize_key(row[0])))
                    # Zero marks override older resume data without editing mpv's files.
                    db.executemany("INSERT OR REPLACE INTO progress VALUES (?,?,0,0,0)",
                                   [(normalize_key(path), now) for path in paths])
                    db.execute("INSERT OR REPLACE INTO cleared_movies VALUES (?,?)", (key, now))
            if remaining != groups:
                db.execute("INSERT OR REPLACE INTO options VALUES ('collections',?)", (json.dumps(remaining),))
        self.options.update(updates)
        if remaining != groups:
            self.options["collections"] = remaining

    def play_counts(self):
        # A playback spanning midnight has a row per day, with the same ID before "|".
        # Older directly sampled sessions have only their integer row ID.
        counts = Counter()
        with self.db() as db:
            for path, count in db.execute("""
                SELECT path, COUNT(DISTINCT coalesce(playback_id, id))
                FROM sessions WHERE finished=1 AND seconds>0 GROUP BY path
            """):
                counts[normalize_key(path)] += count
        return counts

    def library_extras(self):
        with self.db() as db:
            entries = db.execute("SELECT id, kind, title, added, watched, tmdb_ref FROM library_entries").fetchall()
            ratings = dict(db.execute("SELECT id, score FROM personal_ratings ORDER BY updated DESC"))
        return entries, ratings

    @staticmethod
    def _rate(db, key, score):
        if score:
            db.execute("INSERT OR REPLACE INTO personal_ratings VALUES (?,?,?)", (key, score, time.time()))
        else:
            db.execute("DELETE FROM personal_ratings WHERE id=?", (key,))

    def rate(self, key, score):
        with self.db() as db:
            self._rate(db, key, score)

    def save_entry(self, key, kind, title, watched, score, tmdb_ref=""):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if any(name.casefold() == title.casefold() or (tmdb_ref and ref == tmdb_ref) for name, ref in db.execute(
                    "SELECT title, tmdb_ref FROM library_entries WHERE kind=? AND id<>?", (kind, key))):
                raise ValueError(tr("Такая запись уже есть"))
            if key:
                if not db.execute("UPDATE library_entries SET kind=?, title=?, watched=?, tmdb_ref=? WHERE id=?",
                                  (kind, title, watched, tmdb_ref, key)).rowcount:
                    raise ValueError(tr("Обновите библиотеку и повторите попытку"))
            else:
                key = "entry:" + uuid.uuid4().hex
                db.execute("INSERT INTO library_entries VALUES (?,?,?,?,?,?)",
                           (key, kind, title, time.time(), watched, tmdb_ref))
            self._rate(db, key, score)
        return key

    def remove_entry(self, key):
        groups = self.options.get("collections", {})
        remaining = {name: [item for item in members if item != key] for name, members in groups.items()}
        with self.db() as db:
            if not db.execute("DELETE FROM library_entries WHERE id=?", (key,)).rowcount:
                return False
            self._rate(db, key, 0)
            updates = self._remove_title_options(db, {key})
            if remaining != groups:
                db.execute("INSERT OR REPLACE INTO options VALUES ('collections',?)", (json.dumps(remaining),))
        self.options.update(updates)
        if remaining != groups:
            self.options["collections"] = remaining
        return True

    def discover(self, shows):
        if not shows:
            return
        now = time.time()
        with self.db() as db:
            known = dict(db.execute("SELECT path, added FROM discovered"))
            new = {}
            for show in shows:
                if "added" in show:
                    continue
                latest = 0
                for item in show["episodes"]:
                    key = normalize_key(item["path"])
                    stamp = known.get(key)
                    if stamp is None:
                        stamp = now if known else min(item.get("created") or now, now)
                        new[key] = stamp
                    item["added"] = stamp
                    latest = max(latest, stamp)
                show["added"] = latest
            db.executemany("INSERT OR IGNORE INTO discovered VALUES (?,?)", new.items())

    def mark(self, episodes, watched):
        now = time.time()
        with self.db() as db:
            db.executemany("INSERT OR REPLACE INTO progress VALUES (?,?,0,0,?)",
                           [(normalize_key(e["path"]), now + i / 1000000, watched)
                            for i, e in enumerate(episodes)])

    def merge(self, entries, index):
        # An external deletion has no Storage confirmation to save mpv's
        # resume entry before it eventually drops out of the recent files.
        missing = {path: p for path, p in entries.items() if index[path].get("missing")
                   or normalize_key(p.get("original_path")) in self.moved_paths}
        with self.db() as db:
            for path, stamp, pos, dur, done in db.execute("SELECT * FROM progress"):
                if path not in index or entries.get(path, {}).get("updated", 0) > stamp:
                    continue
                missing.pop(path, None)
                if not done and not pos:
                    entries.pop(path, None)
                else:
                    entries[path] = dict(position=pos, duration=dur, finished=bool(done), updated=stamp)
            for path, p in missing.items():
                self._save_progress(db, path, p)

    def sample(self, raw, hit, title, now=None):
        """Credit wall time only for consecutive moving, unpaused samples."""
        now = time.monotonic() if now is None else now
        day = date.today().isoformat()
        active = hit and raw.get("connected") and not raw.get("idle")
        path = normalize_key(raw["path"]) if active else ""
        pos = raw.get("position", 0)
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
            self.current = dict(path=path, series=hit["show"]["id"], title=title,
                                playback=playback, source_id=f"local:{playback}|{day}",
                                label=hit["episode"]["label"], started=time.time(), seconds=0.,
                                day=day, finished=False, id=None, saved=0.)
        session = self.current
        if self.last and self.last[1] == pos and self.last[2] == raw.get("paused"):
            return changed
        if self.last and not self.last[2] and not raw.get("paused"):
            delta = now - self.last[0]
            if 0 < delta <= 2 and 0 < pos - self.last[1] <= 4 * delta + .3:
                session["seconds"] += delta
                session.update(position=pos, duration=raw.get("duration", 0), updated=time.time())
                session["finished"] = completed_watch(pos, session["duration"], end_threshold(self.settings))
        if session["seconds"] == 0:
            session["started"] = time.time()
        self.last = now, pos, raw.get("paused")
        if session["seconds"] - session["saved"] >= 10 or raw.get("paused"):
            changed = self.flush() or changed
        return changed

    def flush(self):
        s = self.current
        if not s or s["seconds"] < 1 or s["seconds"] == s["saved"]:
            return False
        with self.db() as db:
            flags = self.options.get("features", {})
            session_id = s["id"]
            if flags.get("record", True):
                row = db.execute("""INSERT OR REPLACE INTO sessions
                    (id, path, series, title, label, started, seconds, day, finished, source_id)
                    VALUES (:id,:path,:series,:title,:label,:started,:seconds,:day,:finished,:source_id)""", s)
                session_id = row.lastrowid
            if flags.get("progress", True):
                db.execute("""INSERT INTO progress VALUES (:path,:updated,:position,:duration,:finished)
                    ON CONFLICT(path) DO UPDATE SET updated=excluded.updated, position=excluded.position,
                    duration=excluded.duration, finished=excluded.finished WHERE updated < excluded.updated""", s)
        s.update(id=session_id, saved=s["seconds"])
        return True

    def ingest_ledger(self, resolve, record=True, progress=True, limit_bytes=2_000_000):
        """Import new events from the mpv watch_time.lua JSONL ledger.

        Events contain cumulative seconds per local day for each playback session,
        so importing is idempotent (replayed lines never double-count).  The read
        offset is committed together with the imported rows.
        """
        path = Path(self.ledger_path)
        key = str(path)
        try:
            handle = open(path, "rb")
        except OSError:
            return False
        try:
            with handle:
                stat = os.fstat(handle.fileno())
                with self.db() as db:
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
                                offset = 0  # файл переписан/усечён — читаем заново
                    if offset >= stat.st_size:
                        return False
                    handle.seek(offset)
                    chunk = handle.read(max(1, int(limit_bytes)))
                    boundary = chunk.rfind(b"\n")
                    if boundary < 0:
                        return False
                    complete = chunk[:boundary + 1]
                    new_offset = offset + boundary + 1
                    events = []
                    for line in complete.splitlines():
                        if not line.strip():
                            continue
                        try:
                            event = json.loads(line.decode("utf-8-sig", "replace"))
                        except (ValueError, RecursionError):
                            continue
                        if isinstance(event, dict):
                            events.append(event)
                    changed = self._apply_ledger_events(db, events, resolve, record, progress)
                    db.execute(
                        "INSERT OR REPLACE INTO ledger_state (path, offset, size, mtime, ino, tail) "
                        "VALUES (?,?,?,?,?,?)",
                        (key, new_offset, int(stat.st_size), float(stat.st_mtime), ino, complete[-64:]),
                    )
                    return changed
        except OSError:
            return False

    @staticmethod
    def _recordable_days(db, session_id, days, record):
        """Lua reports cumulative counters, including when recording was off.

        Store only a counter boundary per playback day. Replayed events up to
        that boundary cannot restore skipped time or mark a session complete.
        """
        result = {}
        for day, total in days.items():
            source_id = f"lua:{session_id}|{day}"
            if not record:
                db.execute("""
                    INSERT INTO recording_offsets VALUES (?, ?, coalesce(
                        (SELECT seconds FROM sessions WHERE source_id=?), 0))
                    ON CONFLICT(source_id) DO UPDATE SET
                        excluded_through=excluded.excluded_through, credited=excluded.credited
                    WHERE excluded.excluded_through > recording_offsets.excluded_through
                """, (source_id, total, source_id))
                continue
            boundary = db.execute(
                "SELECT excluded_through, credited FROM recording_offsets WHERE source_id=?",
                (source_id,)).fetchone()
            if boundary:
                skipped, prior = boundary
                if total <= skipped:
                    continue
                total = prior + total - skipped
            result[day] = total
        return result

    def _apply_ledger_events(self, db, events, resolve, record, progress):
        changed = False
        now = time.time()
        # A rotated mpv ledger can replay old sessions after a movie is restored.
        cleared = dict(db.execute("SELECT id, cleared FROM cleared_movies"))
        for event in events:
            session_id = str(event.get("id") or "").strip()
            raw_path = str(event.get("path") or "").strip()
            if not _SESSION_ID.match(session_id) or not raw_path:
                continue
            days = event.get("days")
            if not isinstance(days, dict):
                continue
            clean_days = {}
            for day_text, value in list(days.items())[:32]:
                if _parse_day(day_text) is None:
                    continue
                seconds = _finite(value)
                if seconds <= 0:
                    continue
                clean_days[day_text] = min(seconds, 86400.0)
            if not clean_days or sum(clean_days.values()) < 1.0:
                continue
            path_key = normalize_key(raw_path)
            path_key = self.moved_paths.get(path_key, path_key)
            try:
                info = resolve(path_key, event) if callable(resolve) else None
            except Exception:  # noqa: BLE001
                info = None
            if not isinstance(info, dict):
                continue
            series = str(info.get("series") or "")
            title = str(info.get("title") or "")
            label = str(info.get("label") or "")
            at = _epoch(event.get("at"), now)
            started = _epoch(event.get("started"), at)
            if started <= cleared.get(series, 0):
                continue
            position = max(0.0, _finite(event.get("position"), 0.0))
            duration = max(0.0, _finite(event.get("duration"), 0.0))
            # New scripts distinguish EOF from their legacy five-second heuristic.
            eof = event.get("eof", event.get("finished", False))
            finished = bool(eof) or completed_watch(position, duration, end_threshold(self.settings))
            clean_days = self._recordable_days(db, session_id, clean_days, record)
            if clean_days:
                start_day = datetime.fromtimestamp(started).date().isoformat()
                for day_text, seconds in clean_days.items():
                    source_id = f"lua:{session_id}|{day_text}"
                    if db.execute("SELECT 1 FROM removed_sessions WHERE source_id=?", (source_id,)).fetchone():
                        continue
                    if day_text == start_day:
                        seg_started = started
                    else:
                        try:
                            seg_started = datetime.fromisoformat(day_text).timestamp()
                        except (ValueError, OSError, OverflowError):
                            seg_started = started
                    row = db.execute(
                        "SELECT seconds, finished FROM sessions WHERE source_id=?", (source_id,)
                    ).fetchone()
                    if row is None:
                        db.execute(
                            "INSERT INTO sessions (path, series, title, label, started, seconds, day, finished, source_id) "
                            "VALUES (?,?,?,?,?,?,?,?,?)",
                            (path_key, series, title, label, seg_started, seconds, day_text,
                             int(finished), source_id),
                        )
                        changed = True
                    else:
                        old_seconds = _finite(row[0], 0.0)
                        old_finished = bool(row[1])
                        if seconds > old_seconds + 1e-6 or (finished and not old_finished):
                            db.execute(
                                "UPDATE sessions SET seconds=?, finished=?, path=?, series=?, title=?, label=? "
                                "WHERE source_id=?",
                                (max(old_seconds, seconds), int(old_finished or finished),
                                 path_key, series, title, label, source_id),
                            )
                            changed = True
                if finished:
                    cur = db.execute(
                        "UPDATE sessions SET finished=1 WHERE finished=0 AND playback_id=?",
                        (f"lua:{session_id}",),
                    )
                    if cur.rowcount > 0:
                        changed = True
            if progress:
                cur = db.execute(
                    """INSERT INTO progress VALUES (?,?,?,?,?)
                       ON CONFLICT(path) DO UPDATE SET updated=excluded.updated, position=excluded.position,
                       duration=excluded.duration, finished=excluded.finished
                       WHERE progress.updated < excluded.updated OR (
                           progress.updated = excluded.updated AND (
                               progress.position != excluded.position OR
                               progress.duration != excluded.duration OR
                               progress.finished != excluded.finished))""",
                    (path_key, at, position, duration, int(finished)),
                )
                if cur.rowcount > 0:
                    changed = True
        return changed

    def remove_history(self, key, series, all_days):
        """Delete a displayed file/day or the recorded title, including off-screen days."""
        day, _, path = key.partition("|")
        if not path or not _parse_day(day):
            return False
        with self.db() as db:
            db.create_function("file_key", 1, normalize_key)
            db.execute("BEGIN IMMEDIATE")
            # Recheck the selected row in case the library changed during confirmation.
            if not db.execute("""SELECT 1 FROM sessions WHERE day=? AND file_key(path)=?
                                 AND coalesce(series,'')=?""", (day, path, series)).fetchone():
                return False
            if all_days and series:
                where, args = "series=?", (series,)
            elif all_days:
                where, args = "file_key(path)=? AND coalesce(series,'')=''", (path,)
            else:
                where, args = "day=? AND file_key(path)=?", (day, path)
            # The external ledger can be rotated or replayed. Keep only the IDs
            # of erased daily segments so later watches of the same file still count.
            db.execute(f"""INSERT OR IGNORE INTO removed_sessions
                           SELECT source_id FROM sessions WHERE {where} AND source_id LIKE 'lua:%'""", args)
            removed = db.execute(f"DELETE FROM sessions WHERE {where} RETURNING id", args).fetchall()
        if self.current and (self.current["id"],) in removed:
            # Start a new sample instead of rewriting the erased cumulative row.
            self.current = self.last = None
        return True

    def history(self, views, limit, episode_display=None):
        """One card per file and recorded local day, newest activity first."""
        views = views or {}
        library = {}
        for view in views.values():
            for season in view.get("seasons") or []:
                for ep in season.get("episodes") or []:
                    library[normalize_key(ep.get("path"))] = (view, ep)

        groups = {}
        more = False
        with self.db() as db:
            # Limit cards, not sessions. Finish reading the last visible day
            # even if another file was opened between two plays of this one.
            sessions = db.execute("""
                SELECT day, path, series, title, label, started, seconds, finished
                FROM sessions ORDER BY day DESC, started DESC, id DESC
            """)
            last_day = None
            for day, path, series, title, label, started, seconds, finished in sessions:
                if len(groups) >= limit and day != last_day:
                    more = True
                    break
                file_key = normalize_key(path)
                key = (day, file_key)
                if key not in groups:
                    if len(groups) >= limit:
                        more = True
                        continue
                    last_day = day
                    view, ep = library.get(file_key, (views.get(series, {}), {}))
                    # Old sessions store the localized movie label at playback time.
                    movie = view.get("kind") == "movie" or label in ("Фильм", ENGLISH["Фильм"])
                    if movie:
                        label = tr("Фильм")
                    else:
                        label = ep.get("label") or label or ""
                    if ep and episode_display and view.get("kind") != "movie":
                        ep = episode_display(ep)
                    episode_title = str(ep.get("episodeTitle") or "").strip()
                    if episode_title and episode_title != label:
                        label = f"{label} · {episode_title}" if label else episode_title
                    groups[key] = dict(
                        key=f"{day}|{file_key}", series=view.get("id", series),
                        historySeries=series or "", movie=movie,
                        title=view.get("displayTitle") or title, label=label,
                        day=(_parse_day(day) or datetime.fromtimestamp(started).date()).strftime("%d.%m.%Y"),
                        poster=view.get("posterUrl", ""), available=bool(view),
                        seconds=0., finished=False, sessions=[],
                    )
                group = groups[key]
                group["seconds"] += seconds
                group["finished"] |= bool(finished)
                group["sessions"].append(dict(
                    clock=datetime.fromtimestamp(started).strftime("%H:%M:%S"),
                    duration=_history_duration(seconds), finished=bool(finished),
                ))

        for group in groups.values():
            group["sessions"].reverse()
            group["clock"] = group["sessions"][0]["clock"][:5]
            group["duration"] = _history_duration(group.pop("seconds"))
        return dict(rows=list(groups.values()), more=more)

    def recorded_years(self):
        with self.db() as db:
            return [int(year) for year, in db.execute("""
                SELECT DISTINCT substr(day,1,4) FROM sessions
                WHERE seconds > 0 AND day GLOB '[0-9][0-9][0-9][0-9]-??-??' ORDER BY 1 DESC
            """)]

    def annual_report(self, views, year):
        days, titles, months, genres = Counter(), Counter(), Counter(), Counter()
        names, finished = {}, set()
        with self.db() as db:
            rows = db.execute("""
                SELECT day,series,title,path,seconds,finished FROM sessions
                WHERE day >= ? AND day < ? AND seconds > 0 ORDER BY day,started,id
            """, (f"{year:04}-01-01", f"{year:04}-13-01"))
            for day, key, title, path, seconds, done in rows:
                date_seen = _parse_day(day)
                if not date_seen:
                    continue
                view = views.get(key, {})
                key = key or title or path
                names[key] = view.get("displayTitle") or title or tr("Без названия")
                titles[key] += seconds
                days[date_seen] += seconds
                months[date_seen.month] += seconds
                for genre in set(view.get("genres", [])):
                    genres[genre] += seconds
                if done and path:
                    finished.add(normalize_key(path))
        if not days:
            return {}
        streak = longest = 0
        previous = None
        for day in days:
            streak = streak + 1 if previous and (day - previous).days == 1 else 1
            longest = max(streak, longest)
            previous = day
        peak, duration = days.most_common(1)[0]
        best, maximum = months.most_common(1)[0]
        top = [dict(key=key, title=names[key], duration=elapsed(value),
                    poster=views.get(key, {}).get("posterUrl", ""), available=key in views)
               for key, value in titles.most_common(5)]
        return dict(total=elapsed(sum(days.values())), days=len(days), streak=longest,
                    completed=len(finished), count=len(titles), top=top,
                    peak=peak.strftime("%d.%m.%Y"), peakTime=elapsed(duration),
                    bestMonth=best, bestTime=elapsed(maximum),
                    genres=[name for name, _ in sorted(genres.items(), key=lambda p: (-p[1], p[0]))[:3]],
                    months=[dict(time=elapsed(months[i]), fraction=months[i] / maximum)
                            for i in range(1, 13)])

    def stats(self, views, today=None):
        today = today or date.today()
        days, titles = Counter(), Counter()
        names = {}
        completed = set()
        with self.db() as db:
            for day, series, title, path, seconds, done in db.execute(
                    "SELECT day,series,title,path,seconds,finished FROM sessions"):
                days[day] += seconds
                titles[series] += seconds
                names[series] = views.get(series, {}).get("displayTitle", title)
                if done:
                    completed.add(path)
        start = today - timedelta(days=7 * 25 + today.weekday())
        calendar = []
        for i in range(26 * 7):
            d = start + timedelta(days=i)
            seconds = days[d.isoformat()]
            calendar.append(dict(future=d > today, today=d == today, label=d.strftime("%d.%m.%Y"),
                                 time=elapsed(seconds), level=min(1., (seconds / 7200) ** .5), hour=seconds >= 3600))
        top = [dict(title=names[k], duration=elapsed(v), fraction=v / max(titles.values()))
               for k, v in titles.most_common(5)]
        month = today.strftime("%Y-%m")
        return dict(total=elapsed(sum(days.values())), days=len(days), completed=len(completed),
                    year=elapsed(sum(v for k, v in days.items() if k.startswith(str(today.year)))),
                    month=elapsed(sum(v for k, v in days.items() if k.startswith(month))),
                    calendar=calendar, top=top, start=start.strftime("%d.%m"), end=today.strftime("%d.%m"))
