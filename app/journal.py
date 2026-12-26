"""Sample playback and coordinate ledger imports, history and reports."""

import time
import uuid
from collections import Counter
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, NamedTuple, TypedDict

from history import parse_day
from history.ledger import apply_events, ingest_ledger
from history.repository import HistoryRepository
from i18n import ENGLISH, tr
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
            self.current = LiveSession(path=path, series=episode_match["show"]["id"], title=title, playback=playback,
                                       source_id=f"local:{playback}|{day}", label=episode_match["episode"]["label"],
                                       started=time.time(), seconds=0.0, day=day, finished=False, id=None, saved=0.0,
                                       position=position, duration=raw.get("duration", 0), updated=0.0)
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
                session["finished"] = completed_watch(position, session["duration"], end_threshold(self.settings))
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
        self.ledger_path = (Path(ledger_path) if ledger_path is not None else self.repository.path.parent.parent /
                            "watch_time.jsonl")
        self.sampler = SessionSampler(self.settings, self.repository.save_session)
        self.reports = SessionReports(self.repository.db)

        # Bind the public operations once. Mutable state stays on its owner.
        self.annual_report = self.reports.annual_report
        self.history = self.reports.history
        self.recorded_years = self.reports.recorded_years
        self.stats = self.reports.stats
        self.db = self.repository.db
        self.library_extras = self.repository.library_extras
        self.mark = self.repository.mark
        self.play_counts = self.repository.play_counts
        self.rate = self.repository.rate
        self.save = self.repository.save
        self.save_entry = self.repository.save_entry
        self.finish_session = self.sampler.finish
        self.flush = self.sampler.flush
        self.sample = self.sampler.sample

    @property
    def options(self):
        return self.repository.options

    @property
    def current(self):
        return self.sampler.current

    def remove_history(self, key, series, all_days):
        removed = self.repository.remove_history(key, series, all_days)
        if removed is None:
            return False
        if self.current and self.current["id"] in removed:
            # A later sample must never rewrite an erased row.
            self.sampler.reset()
        return True

    def ingest_ledger(self, resolve, record=True, progress=True, limit_bytes=2_000_000, *, drain=False):
        return ingest_ledger(self.ledger_path, self.repository.db, self.apply_ledger_events, resolve, record, progress,
                             limit_bytes, drain=drain)

    def apply_ledger_events(self, db, events, resolve, record, progress):
        return apply_events(db, events, resolve, record, progress, self.repository.moved_paths, self.settings,
                            self.options.get("record_since", 0))

def elapsed(seconds):
    hours, minutes = divmod(int(seconds) // 60, 60)
    if hours:
        return tr("{} ч {:02} мин").format(hours, minutes)
    return tr("{} мин").format(minutes) if minutes else tr("{} с").format(int(seconds))

def _history_duration(seconds):
    # Keep short plays visible even when the daily total exceeds a minute.
    whole = int(seconds)
    if whole < 1:
        return tr("меньше секунды")
    rest = whole % 60
    if whole < 60 or not rest:
        return elapsed(whole)
    return f"{elapsed(whole)} {elapsed(rest)}"

class SessionReports:
    def __init__(self, connect):
        self.db = connect
        self._catalog_revision = None
        self._locations = {}
        self._revision = None
        self._cache = {}

    def _query(self, key, read_rows):
        # The revision is transactional and shared by every writer, including
        # relinking, manual deletion, imports and the live sampler.
        with self.db() as db:
            db.execute("BEGIN")
            (revision, ) = db.execute("SELECT revision FROM session_revision").fetchone()
            if revision != self._revision:
                self._cache.clear()
                self._revision = revision
            if key not in self._cache:
                self._cache[key] = read_rows(db)
            return self._cache[key]

    def _episode_locations(self, views, revision):
        if revision is None or revision != self._catalog_revision:
            self._locations = {
                normalize_key(episode.get("path")): (key, season_index, episode_index)
                for key, view in views.items()
                for season_index, season in enumerate(view.get("seasons") or [])
                for episode_index, episode in enumerate(season.get("episodes") or [])
            }
            self._catalog_revision = revision
        return self._locations

    def history(self, views, limit, episode_display=None, revision=None):
        """One card per file and day. Reuse coordinates but always read current labels."""
        views = views or {}
        locations = self._episode_locations(views, revision)
        groups: dict[tuple[str, str], dict] = {}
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
                    view, episode = views.get(series, {}), {}
                    if file_key in locations:
                        show_id, season_index, episode_index = locations[file_key]
                        view = views[show_id]
                        episode = view["seasons"][season_index]["episodes"][episode_index]
                    # Old sessions store the localized movie label at playback time.
                    movie = view.get("kind") == "movie" or label in ("Фильм", ENGLISH["Фильм"])
                    if movie:
                        label = tr("Фильм")
                    else:
                        label = episode.get("label") or label or ""
                    if episode and episode_display and view.get("kind") != "movie":
                        episode = episode_display(episode)
                    episode_title = str(episode.get("episodeTitle") or "").strip()
                    if episode_title and episode_title != label:
                        label = f"{label} · {episode_title}" if label else episode_title
                    groups[key] = dict(
                        key=f"{day}|{file_key}", series=view.get("id", series), historySeries=series or "", movie=movie,
                        title=view.get("displayTitle") or title, label=label,
                        day=(parse_day(day) or datetime.fromtimestamp(started).date()).strftime("%d.%m.%Y"),
                        poster=view.get("posterUrl",
                                        ""), available=bool(view), seconds=0.0, finished=False, sessions=[])
                group = groups[key]
                group["seconds"] += seconds
                group["finished"] |= bool(finished)
                group["sessions"].append(
                    dict(clock=datetime.fromtimestamp(started).strftime("%H:%M:%S"),
                         duration=_history_duration(seconds), finished=bool(finished)))

        for group in groups.values():
            group["sessions"].reverse()
            group["clock"] = group["sessions"][0]["clock"][:5]
            group["duration"] = _history_duration(group.pop("seconds"))
        return dict(rows=list(groups.values()), more=more)

    def recorded_years(self):
        return list(
            self._query(
                "years", lambda db: tuple(
                    int(year) for (year, ) in db.execute("""
            SELECT DISTINCT substr(day,1,4) FROM sessions
            WHERE seconds > 0 AND day GLOB '[0-9][0-9][0-9][0-9]-??-??' ORDER BY 1 DESC
        """))))

    def annual_report(self, views, year):
        days: Counter[date] = Counter()
        titles: Counter[str] = Counter()
        months: Counter[int] = Counter()
        genres: Counter[str] = Counter()
        names, finished = {}, set()
        rows = self._query(("annual", year), lambda db: db.execute(
            """
            SELECT day, series, title, path, SUM(seconds), MAX(finished) FROM sessions
            WHERE day >= ? AND day < ? AND seconds > 0
            GROUP BY day, series, title, path ORDER BY day, MIN(started), MIN(id)
        """, (f"{year:04}-01-01", f"{year:04}-13-01")).fetchall())
        for day, key, title, path, seconds, done in rows:
            date_seen = parse_day(day)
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
        top = [
            dict(key=key, title=names[key], duration=elapsed(value), poster=views.get(key, {}).get("posterUrl", ""),
                 available=key in views) for key, value in titles.most_common(5)
        ]
        return dict(
            total=elapsed(sum(days.values())), days=len(days), streak=longest, completed=len(finished),
            count=len(titles), top=top, peak=peak.strftime("%d.%m.%Y"), peakTime=elapsed(duration), bestMonth=best,
            bestTime=elapsed(maximum), genres=[
                name
                for name, _ in sorted(genres.items(), key=lambda genre_total: (-genre_total[1], genre_total[0]))[:3]
            ], months=[dict(time=elapsed(months[i]), fraction=months[i] / maximum) for i in range(1, 13)])

    @staticmethod
    def _totals(db):
        days = Counter(dict(db.execute("SELECT day,SUM(seconds) FROM sessions WHERE day IS NOT NULL GROUP BY day")))
        top = db.execute("""
            WITH leaders AS (
                SELECT MAX(id) AS latest, SUM(seconds) AS duration, MIN(id) AS first_seen
                FROM sessions GROUP BY series HAVING SUM(seconds)>0
                ORDER BY duration DESC, first_seen LIMIT 5
            )
            SELECT series, title, duration FROM leaders JOIN sessions ON sessions.id=leaders.latest
            ORDER BY duration DESC, first_seen
        """).fetchall()
        (completed, ) = db.execute("SELECT count(DISTINCT path) FROM sessions WHERE finished=1").fetchone()
        return days, top, completed

    def stats(self, views, today=None):
        today = today or date.today()
        days, leaders, completed = self._query("totals", self._totals)
        start = today - timedelta(days=7 * 25 + today.weekday())
        calendar = []
        for i in range(26 * 7):
            calendar_day = start + timedelta(days=i)
            seconds = days[calendar_day.isoformat()]
            calendar.append(
                dict(future=calendar_day > today, today=calendar_day == today, label=calendar_day.strftime("%d.%m.%Y"),
                     time=elapsed(seconds), level=min(1.0, (seconds / 7200)**0.5), hour=seconds >= 3600))
        top = [
            dict(title=views.get(key, {}).get("displayTitle", title), duration=elapsed(seconds),
                 fraction=seconds / leaders[0][2]) for key, title, seconds in leaders
        ]
        month = today.strftime("%Y-%m")
        return dict(
            total=elapsed(sum(days.values())), days=len(days), completed=completed, year=elapsed(
                sum(daily_seconds for date_key, daily_seconds in days.items() if date_key.startswith(str(today.year)))),
            month=elapsed(sum(daily_seconds for date_key, daily_seconds in days.items() if date_key.startswith(month))),
            calendar=calendar, top=top, start=start.strftime("%d.%m"), end=today.strftime("%d.%m"))
