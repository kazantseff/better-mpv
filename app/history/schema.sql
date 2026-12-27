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
CREATE TABLE IF NOT EXISTS manual_watches (path TEXT PRIMARY KEY, count INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY, path TEXT, series TEXT,
    title TEXT, label TEXT, started REAL, seconds REAL, day TEXT, finished INT,
    source_id TEXT);
CREATE INDEX IF NOT EXISTS calendar ON sessions(day);
CREATE TABLE IF NOT EXISTS recording_offsets (
    source_id TEXT PRIMARY KEY, excluded_through REAL NOT NULL, credited REAL NOT NULL);
CREATE TABLE IF NOT EXISTS removed_sessions (source_id TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS ledger_state (path TEXT PRIMARY KEY, offset INTEGER,
    size INTEGER, mtime REAL, ino INTEGER, tail BLOB);
