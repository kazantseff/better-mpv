"""Match moved local videos without modifying media or mpv's resume files."""

import hashlib
import os
import time
import uuid
from collections import defaultdict

from media import normalize_key

def fingerprint(path, previous):
    """Bound disk reads to 192 KiB per new/changed video. Ignore files still changing."""
    try:
        stat = os.stat(path)
        size = stat.st_size
        if not size:
            return None
        stamp = size, stat.st_mtime_ns
        if previous and previous[:2] == stamp:
            return previous
        digest = hashlib.sha256()
        chunk = 65536
        with open(path, "rb") as stream:
            for offset in sorted({0, max(0, (size - chunk) // 2), max(0, size - chunk)}):
                stream.seek(offset)
                data = stream.read(chunk)
                if len(data) != min(size, chunk):
                    return None
                digest.update(data)
        after = os.stat(path)
        if stamp == (after.st_size, after.st_mtime_ns):
            return (*stamp, digest.hexdigest())
    except OSError:
        pass
    return None

def _absent(path):
    try:
        os.stat(path)
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False

def _move_path(db, old, new):
    db.execute("UPDATE sessions SET path=? WHERE path=?", (new, old))
    db.execute("UPDATE OR IGNORE discovered SET path=? WHERE path=?", (new, old))
    db.execute(
        """INSERT INTO progress SELECT ?,updated,position,duration,finished
                  FROM progress WHERE path=?
                  ON CONFLICT(path) DO UPDATE SET updated=excluded.updated, position=excluded.position,
                      duration=excluded.duration, finished=excluded.finished
                  WHERE progress.updated < excluded.updated""", (new, old))
    db.execute("DELETE FROM progress WHERE path=?", (old, ))
    db.execute("UPDATE OR REPLACE manual_watches SET path=? WHERE path=?", (new, old))
    db.execute("UPDATE moved_paths SET target=? WHERE target=?", (new, old))
    db.execute("INSERT OR REPLACE INTO moved_paths VALUES (?,?)", (old, new))
    db.execute("DELETE FROM fingerprints WHERE path=?", (old, ))

def _match_moves(shows, saved, retained, known):
    """Match unique files and accept only one-to-one folder moves before writing any changes."""
    live, samples = {}, {}
    sources, targets = defaultdict(list), defaultdict(list)
    for path, (size, _, digest, key, kind, _) in saved.items():
        sources[kind, size, digest].append(path)
    for show in shows:
        for episode in show["episodes"]:
            path = normalize_key(episode["path"])
            live[path] = show
            sample = fingerprint(episode["path"], saved.get(path))
            if sample:
                samples[path] = sample[:3]
                targets[show["kind"], sample[0], sample[2]].append(path)

    # A split, a merge, an existing copy or a duplicate fingerprint is ambiguous.
    owners, destinations = defaultdict(set), defaultdict(set)
    moves = {}
    for show in shows:
        directory = normalize_key(show["show_dir"])
        if directory in retained:
            owners[directory].add(retained[directory])
            destinations[retained[directory]].add(directory)
    for signature, paths in targets.items():
        prior = sources[signature]
        if len(paths) != 1 or len(prior) != 1:
            continue
        old, new = prior[0], paths[0]
        if new in saved or old in live or not _absent(old):
            continue
        key = saved[old][3]
        if key not in known:
            continue
        directory = normalize_key(live[new]["show_dir"])
        moves[new] = old
        owners[directory].add(key)
        destinations[key].add(directory)

    assignments = {}
    for directory, keys in owners.items():
        if len(keys) == 1:
            key = next(iter(keys))
            if len(destinations[key]) == 1:
                assignments[directory] = key
    return live, samples, moves, assignments

def identify(journal, shows):
    # Keep disk I/O outside the write transaction.
    with journal.db() as db:
        saved = {
            path: (size, stamp, digest, key, kind, folder)
            for path, size, stamp, digest, key, kind, folder in db.execute("SELECT * FROM fingerprints")
        }
        retained = {
            normalize_key(path): key
            for key, path in db.execute(
                "SELECT id,path FROM retained_movies UNION ALL SELECT id,path FROM retained_series")
        }
        folders = dict(db.execute("SELECT * FROM original_titles"))

    known = set(retained.values())
    live, samples, moves, assignments = _match_moves(shows, saved, retained, known)
    updates = []
    with journal.db() as db:
        for show in shows:
            directory = normalize_key(show["show_dir"])
            key = retained.get(directory) or assignments.get(directory)
            if not key:
                key = show["id"] if show["id"] not in known else uuid.uuid4().hex
            show["id"] = key
            if key in known and directory not in retained:
                table = "retained_movies" if show["kind"] == "movie" else "retained_series"
                db.execute(f"UPDATE {table} SET path=?, root=? WHERE id=?", (show["show_dir"], show["root"], key))
            for episode in show["episodes"]:
                path = normalize_key(episode["path"])
                old = moves.get(path)
                if old and saved[old][3] == key:
                    _move_path(db, old, path)
                    if directory not in retained:
                        folders[key] = saved[old][5]
                        db.execute("INSERT OR REPLACE INTO original_titles VALUES (?,?)", (key, folders[key]))
                if path in samples:
                    record = (*samples[path], key, show["kind"], folders.get(key, show["folder"]))
                    if saved.get(path) != record:
                        updates.append((path, *record))
            if key in folders:
                show["folder"] = folders[key]
        db.executemany("INSERT OR REPLACE INTO fingerprints VALUES (?,?,?,?,?,?,?)", updates)
        aliases = dict(db.execute("SELECT * FROM moved_paths"))
        for path in aliases.keys() & live.keys():
            if aliases[path] != path:
                # A different file has occupied a moved video's old path. Mask stale
                # mpv resume data without editing the external progress file.
                db.execute("INSERT OR IGNORE INTO progress VALUES (?,?,0,0,0)", (path, time.time()))
            db.execute("DELETE FROM moved_paths WHERE path=?", (path, ))
            del aliases[path]
    journal.original_titles = folders
    journal.moved_paths = aliases
