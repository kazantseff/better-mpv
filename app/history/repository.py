"""SQLite persistence for library settings, retained titles and watch history."""

import json
import sqlite3
import time
import uuid
from collections import Counter
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from history import parse_day

if TYPE_CHECKING:
    from journal import LiveSession
from i18n import tr
from library.models import IndexedPath, PlaybackProgress
from media import normalize_key


class LibraryEntry(NamedTuple):
    id: str
    kind: str
    title: str
    added: float
    watch_count: int
    tmdb_ref: str

    @property
    def is_watched(self) -> bool:
        return self.watch_count > 0


class HistoryRepository:
    def __init__(self, directory):
        self.path = Path(directory) / "viewing.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            self._create_tables(db)
            self._migrate(db)
            self.options = {
                option_key: json.loads(option_value)
                for option_key, option_value in db.execute("SELECT * FROM options")
            }
        self.moved_paths = {}
        self.original_titles = {}

    @staticmethod
    def _create_tables(db):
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
        db.execute("CREATE TABLE IF NOT EXISTS session_revision (id INTEGER PRIMARY KEY, revision INTEGER)")
        db.execute("INSERT OR IGNORE INTO session_revision VALUES(1,0)")
        for operation in ("INSERT", "UPDATE", "DELETE"):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS sessions_after_{operation}
                               AFTER {operation} ON sessions BEGIN
                               UPDATE session_revision SET revision=revision+1 WHERE id=1; END""")

    @staticmethod
    def _migrate(db):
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
        db.execute(
            "CREATE INDEX IF NOT EXISTS completed_sessions ON sessions(path, source_id) "
            "WHERE finished=1 AND seconds>0"
        )
        ledger_columns = {row[1] for row in db.execute("PRAGMA table_info(ledger_state)")}
        if "tail" not in ledger_columns:
            db.execute("ALTER TABLE ledger_state ADD COLUMN tail BLOB")

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            yield db

    def save(self, name, value):
        changes = {name: value}
        if (
            name == "features"
            and value.get("record")
            and not self.options.get("features", {}).get("record", True)
        ):
            # Persist the new policy and its boundary in a single transaction.
            changes["record_since"] = int(time.time())
        with self.db() as db:
            db.executemany(
                "INSERT OR REPLACE INTO options VALUES (?,?)",
                ((key, json.dumps(item)) for key, item in changes.items()),
            )
        self.options.update(changes)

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
        absent = {
            normalize_key(path): (path, stamp)
            for path, stamp in saved.items()
            if normalize_key(path) not in (moved or {})
        }
        paths = {}
        for episode in show["episodes"]:
            path = episode["path"]
            _, stamp = absent.pop(normalize_key(path), (path, 0))
            paths[path] = episode.get("added", stamp)
        paths.update(absent.values())
        series_row = (*row, show["kind"], json.dumps(paths))
        if series_row != prior:
            db.execute("INSERT OR REPLACE INTO retained_series VALUES (?,?,?,?,?,?)", series_row)
        return dict(absent.values())

    def sync_titles(self, shows):
        """Remember files on disk and return missing movies and episodes."""
        missing: list[tuple[str, str, str, float, str, dict[str, float] | None]] = []
        with self.db() as db:
            movies = {row[0]: row for row in db.execute("SELECT * FROM retained_movies")}
            series = {row[0]: row for row in db.execute("SELECT * FROM retained_series")}
            for show in shows:
                saved = movies if show["kind"] == "movie" else series
                absent = self._save_card(db, show, saved.pop(show["id"], None), self.moved_paths)
                if absent:
                    missing.append(
                        (
                            show["id"],
                            show["show_dir"],
                            show["root"],
                            show.get("added", 0),
                            show["kind"],
                            absent,
                        )
                    )
        missing.extend((key, path, root, added, "movie", None) for key, path, root, added in movies.values())
        missing.extend(
            (key, path, root, added, kind, json.loads(data))
            for key, path, root, added, kind, data in series.values()
        )
        return missing

    def retain_title(self, show):
        """Ensure the card and per-episode resume data are durable before Storage deletes files."""
        table = "retained_movies" if show["kind"] == "movie" else "retained_series"
        with self.db() as db:
            prior = db.execute(f"SELECT * FROM {table} WHERE id=?", (show["id"],)).fetchone()
            self._save_card(db, show, prior)
            for episode in show["episodes"]:
                progress = episode.get("progress")
                if progress:
                    self._save_progress(db, normalize_key(episode["path"]), progress)

    @staticmethod
    def _save_progress(db, path, progress):
        db.execute(
            """
            INSERT INTO progress VALUES (?,?,?,?,?)
            ON CONFLICT(path) DO UPDATE SET updated=excluded.updated,
                position=excluded.position, duration=excluded.duration, finished=excluded.finished
            WHERE progress.updated < excluded.updated
        """,
            (path, progress["updated"], progress["position"], progress["duration"], progress["finished"]),
        )

    def _remove_title_options(self, db, keys):
        updates = {}
        for name in ("matches", "following"):
            before = self.options.get(name, {})
            if before.keys() & keys:
                updates[name] = {
                    option_key: option_value
                    for option_key, option_value in before.items()
                    if option_key not in keys
                }
                db.execute("INSERT OR REPLACE INTO options VALUES (?,?)", (name, json.dumps(updates[name])))
        return updates

    def remove_titles(self, keys, erase):
        groups = self.options.get("collections", {})
        remaining = {name: [key for key in members if key not in keys] for name, members in groups.items()}
        with self.db() as db:
            updates = self._remove_title_options(db, set(keys))
            now = time.time()
            for key in keys:
                row = db.execute(
                    "DELETE FROM retained_movies WHERE id=? RETURNING path, NULL", (key,)
                ).fetchone()
                if not row:
                    row = db.execute(
                        "DELETE FROM retained_series WHERE id=? RETURNING path, episodes", (key,)
                    ).fetchone()
                if not row:
                    raise ValueError(tr("Обновите библиотеку и повторите попытку"))
                db.execute("DELETE FROM original_titles WHERE id=?", (key,))
                db.execute(
                    "DELETE FROM moved_paths WHERE target IN (SELECT path FROM fingerprints WHERE title_id=?)",
                    (key,),
                )
                db.execute("DELETE FROM fingerprints WHERE title_id=?", (key,))
                if erase:
                    paths = json.loads(row[1]) if row[1] else [row[0]]
                    if row[1]:
                        db.execute("DELETE FROM sessions WHERE series=?", (key,))
                    else:
                        db.execute(
                            "DELETE FROM sessions WHERE series=? OR path=?", (key, normalize_key(row[0]))
                        )
                    # Zero marks override older resume data without editing mpv's files.
                    db.executemany(
                        "INSERT OR REPLACE INTO progress VALUES (?,?,0,0,0)",
                        [(normalize_key(path), now) for path in paths],
                    )
                    db.execute("INSERT OR REPLACE INTO cleared_movies VALUES (?,?)", (key, now))
            if remaining != groups:
                db.execute(
                    "INSERT OR REPLACE INTO options VALUES ('collections',?)", (json.dumps(remaining),)
                )
        self.options.update(updates)
        if remaining != groups:
            self.options["collections"] = remaining

    def play_counts(self):
        # A playback spanning midnight has a row per day, with the same ID before "|".
        # Older directly sampled sessions have only their integer row ID.
        counts: Counter[str] = Counter()
        with self.db() as db:
            for path, count in db.execute("""
                SELECT path, COUNT(DISTINCT coalesce(playback_id, id))
                FROM sessions WHERE finished=1 AND seconds>0 GROUP BY path
            """):
                counts[normalize_key(path)] += count
        return counts

    def library_extras(self) -> tuple[list[LibraryEntry], dict[str, int]]:
        # Keep the legacy SQLite column named watched for older installations.
        with self.db() as db:
            entries = db.execute(
                "SELECT id, kind, title, added, watched, tmdb_ref FROM library_entries"
            ).fetchall()
            ratings = dict(db.execute("SELECT id, score FROM personal_ratings ORDER BY updated DESC"))
        return [LibraryEntry(*entry) for entry in entries], ratings

    @staticmethod
    def _rate(db, key, score):
        if score:
            db.execute("INSERT OR REPLACE INTO personal_ratings VALUES (?,?,?)", (key, score, time.time()))
        else:
            db.execute("DELETE FROM personal_ratings WHERE id=?", (key,))

    def rate(self, key, score):
        with self.db() as db:
            self._rate(db, key, score)

    def save_entry(self, key, kind, title, watch_count, score, tmdb_ref=""):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if any(
                name.casefold() == title.casefold() or (tmdb_ref and ref == tmdb_ref)
                for name, ref in db.execute(
                    "SELECT title, tmdb_ref FROM library_entries WHERE kind=? AND id<>?", (kind, key)
                )
            ):
                raise ValueError(tr("Такая запись уже есть"))
            if key:
                if not db.execute(
                    "UPDATE library_entries SET kind=?, title=?, watched=?, tmdb_ref=? WHERE id=?",
                    (kind, title, watch_count, tmdb_ref, key),
                ).rowcount:
                    raise ValueError(tr("Обновите библиотеку и повторите попытку"))
            else:
                key = "entry:" + uuid.uuid4().hex
                db.execute(
                    "INSERT INTO library_entries VALUES (?,?,?,?,?,?)",
                    (key, kind, title, time.time(), watch_count, tmdb_ref),
                )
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
                db.execute(
                    "INSERT OR REPLACE INTO options VALUES ('collections',?)", (json.dumps(remaining),)
                )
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
                latest = 0.0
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

    def mark(self, episodes, is_watched):
        now = time.time()
        with self.db() as db:
            db.executemany(
                "INSERT OR REPLACE INTO progress VALUES (?,?,0,0,?)",
                [
                    (normalize_key(episode["path"]), now + i / 1000000, is_watched)
                    for i, episode in enumerate(episodes)
                ],
            )

    def merge(self, entries: dict[str, PlaybackProgress], index: dict[str, IndexedPath]) -> None:
        # An external deletion has no Storage confirmation to save mpv's
        # resume entry before it eventually drops out of the recent files.
        missing = {
            path: progress
            for path, progress in entries.items()
            if index[path].get("missing") or normalize_key(progress.get("original_path")) in self.moved_paths
        }
        with self.db() as db:
            for path, stamp, position, duration, done in db.execute("SELECT * FROM progress"):
                if path not in index or (entries[path]["updated"] if path in entries else 0) > stamp:
                    continue
                missing.pop(path, None)
                if not done and not position:
                    entries.pop(path, None)
                else:
                    entries[path] = dict(
                        position=position, duration=duration, finished=bool(done), updated=stamp
                    )
            for path, progress in missing.items():
                self._save_progress(db, path, progress)

    def save_session(self, session: "LiveSession") -> int | None:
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
        return session_id

    def remove_history(self, key, series, all_days):
        """Delete a displayed file/day or the recorded title, including off-screen days."""
        day, _, path = key.partition("|")
        if not path or not parse_day(day):
            return None
        with self.db() as db:
            db.create_function("file_key", 1, normalize_key)
            db.execute("BEGIN IMMEDIATE")
            # Recheck the selected row in case the library changed during confirmation.
            if not db.execute(
                """SELECT 1 FROM sessions WHERE day=? AND file_key(path)=?
                                 AND coalesce(series,'')=?""",
                (day, path, series),
            ).fetchone():
                return None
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
        return {row[0] for row in removed}
