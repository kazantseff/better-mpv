"""Read-only session summaries. Keep metadata and translations out of cached data."""

from collections import Counter
from datetime import date, datetime, timedelta

from history.dates import parse_day
from i18n import ENGLISH, tr
from media import normalize_key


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
            (revision,) = db.execute("SELECT revision FROM session_revision").fetchone()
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
                    movie = view.get("kind") == "movie" or label in (
                        "Фильм",
                        ENGLISH["Фильм"],
                    )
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
                        key=f"{day}|{file_key}",
                        series=view.get("id", series),
                        historySeries=series or "",
                        movie=movie,
                        title=view.get("displayTitle") or title,
                        label=label,
                        day=(parse_day(day) or datetime.fromtimestamp(started).date()).strftime("%d.%m.%Y"),
                        poster=view.get("posterUrl", ""),
                        available=bool(view),
                        seconds=0.0,
                        finished=False,
                        sessions=[],
                    )
                group = groups[key]
                group["seconds"] += seconds
                group["finished"] |= bool(finished)
                group["sessions"].append(
                    dict(
                        clock=datetime.fromtimestamp(started).strftime("%H:%M:%S"),
                        duration=_history_duration(seconds),
                        finished=bool(finished),
                    )
                )

        for group in groups.values():
            group["sessions"].reverse()
            group["clock"] = group["sessions"][0]["clock"][:5]
            group["duration"] = _history_duration(group.pop("seconds"))
        return dict(rows=list(groups.values()), more=more)

    def recorded_years(self):
        return list(
            self._query(
                "years",
                lambda db: tuple(
                    int(year)
                    for (year,) in db.execute("""
            SELECT DISTINCT substr(day,1,4) FROM sessions
            WHERE seconds > 0 AND day GLOB '[0-9][0-9][0-9][0-9]-??-??' ORDER BY 1 DESC
        """)
                ),
            )
        )

    def annual_report(self, views, year):
        days: Counter[date] = Counter()
        titles: Counter[str] = Counter()
        months: Counter[int] = Counter()
        genres: Counter[str] = Counter()
        names, finished = {}, set()
        rows = self._query(
            ("annual", year),
            lambda db: db.execute(
                """
            SELECT day, series, title, path, SUM(seconds), MAX(finished) FROM sessions
            WHERE day >= ? AND day < ? AND seconds > 0
            GROUP BY day, series, title, path ORDER BY day, MIN(started), MIN(id)
        """,
                (f"{year:04}-01-01", f"{year:04}-13-01"),
            ).fetchall(),
        )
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
            dict(
                key=key,
                title=names[key],
                duration=elapsed(value),
                poster=views.get(key, {}).get("posterUrl", ""),
                available=key in views,
            )
            for key, value in titles.most_common(5)
        ]
        return dict(
            total=elapsed(sum(days.values())),
            days=len(days),
            streak=longest,
            completed=len(finished),
            count=len(titles),
            top=top,
            peak=peak.strftime("%d.%m.%Y"),
            peakTime=elapsed(duration),
            bestMonth=best,
            bestTime=elapsed(maximum),
            genres=[
                name
                for name, _ in sorted(
                    genres.items(), key=lambda genre_total: (-genre_total[1], genre_total[0])
                )[:3]
            ],
            months=[dict(time=elapsed(months[i]), fraction=months[i] / maximum) for i in range(1, 13)],
        )

    @staticmethod
    def _totals(db):
        days = Counter(
            dict(db.execute("SELECT day,SUM(seconds) FROM sessions WHERE day IS NOT NULL GROUP BY day"))
        )
        top = db.execute("""
            WITH leaders AS (
                SELECT MAX(id) AS latest, SUM(seconds) AS duration, MIN(id) AS first_seen
                FROM sessions GROUP BY series HAVING SUM(seconds)>0
                ORDER BY duration DESC, first_seen LIMIT 5
            )
            SELECT series, title, duration FROM leaders JOIN sessions ON sessions.id=leaders.latest
            ORDER BY duration DESC, first_seen
        """).fetchall()
        (completed,) = db.execute("SELECT count(DISTINCT path) FROM sessions WHERE finished=1").fetchone()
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
                dict(
                    future=calendar_day > today,
                    today=calendar_day == today,
                    label=calendar_day.strftime("%d.%m.%Y"),
                    time=elapsed(seconds),
                    level=min(1.0, (seconds / 7200) ** 0.5),
                    hour=seconds >= 3600,
                )
            )
        top = [
            dict(
                title=views.get(key, {}).get("displayTitle", title),
                duration=elapsed(seconds),
                fraction=seconds / leaders[0][2],
            )
            for key, title, seconds in leaders
        ]
        month = today.strftime("%Y-%m")
        return dict(
            total=elapsed(sum(days.values())),
            days=len(days),
            completed=completed,
            year=elapsed(
                sum(
                    daily_seconds
                    for date_key, daily_seconds in days.items()
                    if date_key.startswith(str(today.year))
                )
            ),
            month=elapsed(
                sum(daily_seconds for date_key, daily_seconds in days.items() if date_key.startswith(month))
            ),
            calendar=calendar,
            top=top,
            start=start.strftime("%d.%m"),
            end=today.strftime("%d.%m"),
        )
