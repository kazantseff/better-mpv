"""Local viewing sessions and library preferences, separate from mpv's files."""
from collections import Counter
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sqlite3
import time

from media import normalize_key


def elapsed(seconds):
    hours, minutes = divmod(int(seconds) // 60, 60)
    if hours:
        return f"{hours} ч {minutes:02} мин"
    return f"{minutes} мин" if minutes else f"{int(seconds)} с"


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
    def __init__(self, directory):
        self.path = Path(directory) / "viewing.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS discovered (path TEXT PRIMARY KEY, added REAL);
                CREATE TABLE IF NOT EXISTS options (name TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS progress (path TEXT PRIMARY KEY, updated REAL,
                    position REAL, duration REAL, finished INT);
                CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY, path TEXT, series TEXT,
                    title TEXT, label TEXT, started REAL, seconds REAL, day TEXT, finished INT);
                CREATE INDEX IF NOT EXISTS calendar ON sessions(day);
            """)
            self.options = {k: json.loads(v) for k, v in db.execute("SELECT * FROM options")}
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
        with self.db() as db:
            for path, stamp, pos, dur, done in db.execute("SELECT * FROM progress"):
                if path not in index or entries.get(path, {}).get("updated", 0) > stamp:
                    continue
                if not done and not pos:
                    entries.pop(path, None)
                else:
                    entries[path] = dict(position=pos, duration=dur, finished=bool(done), updated=stamp)

    def sample(self, raw, hit, title, now=None):
        """Credit wall time only for consecutive moving, unpaused samples."""
        now = time.monotonic() if now is None else now
        day = date.today().isoformat()
        active = hit and raw.get("connected") and not raw.get("idle")
        path = normalize_key(raw["path"]) if active else ""
        pos = raw.get("position", 0)
        changed = False
        if self.current and (self.current["path"] != path or self.current["day"] != day):
            changed = self.flush()
            self.current = self.last = None
        if not active:
            return changed
        if not self.current:
            self.current = dict(path=path, series=hit["show"]["id"], title=title,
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
                session["finished"] = session["duration"] > 0 and pos >= session["duration"] - min(5, session["duration"] * .05)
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
                    VALUES (:id,:path,:series,:title,:label,:started,:seconds,:day,:finished)""", s)
                session_id = row.lastrowid
            if flags.get("progress", True):
                db.execute("""INSERT INTO progress VALUES (:path,:updated,:position,:duration,:finished)
                    ON CONFLICT(path) DO UPDATE SET updated=excluded.updated, position=excluded.position,
                    duration=excluded.duration, finished=excluded.finished WHERE updated < excluded.updated""", s)
        s.update(id=session_id, saved=s["seconds"])
        return True

    def history(self, views, limit):
        rows = []
        with self.db() as db:
            for series, title, label, start, seconds, done in db.execute(
                    "SELECT series,title,label,started,seconds,finished FROM sessions ORDER BY started DESC, id DESC LIMIT ?",
                    (limit + 1,)):
                stamp = datetime.fromtimestamp(start)
                view = views.get(series, {})
                rows.append(dict(series=series, title=view.get("displayTitle", title), label=label,
                                 day=stamp.strftime("%d.%m.%Y"), clock=stamp.strftime("%H:%M"),
                                 duration=elapsed(seconds), finished=bool(done),
                                 poster=view.get("posterUrl", ""), available=bool(view)))
        return dict(rows=rows[:limit], more=len(rows) > limit)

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
