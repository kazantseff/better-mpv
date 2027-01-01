"""Player-side viewing time: mpv watch_time.lua ledger import and calendar."""
from datetime import date, datetime, time as dtime, timedelta
import json
import logging
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import time
import unittest
import wave

from bridge import ControlBridge
from config import load_settings
from media import normalize_key
from player import default_state


class WatchTimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.paths = []
        for name in ("Test.S01E01.1080p", "Test.S01E02.720p"):
            path = self.root / "Media" / "Test" / (name + ".mkv")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
            self.paths.append(str(path))
        self.app = self.open()

    def open(self):
        app = ControlBridge(str(self.root), str(self.root), logger=logging.getLogger("test-watch-time"))
        self.addCleanup(app.shutdown)
        app.settings["library_roots"] = [str(self.root / "Media")]
        app.tmdb.prefetch = lambda shows: False
        app.components.scans.reload(True, True)
        return app

    @staticmethod
    def event(session_id, path, days, *, started, at, finished=False, position=0.0, duration=500.0, extra=None):
        payload = {
            "v": 1, "id": session_id, "path": path, "started": started, "at": at,
            "total": sum(days.values()), "days": days, "finished": finished,
            "position": position, "duration": duration,
        }
        if extra:
            payload.update(extra)
        return payload

    def append_ledger(self, events, newline=True):
        path = self.app.journal.ledger_path
        path.parent.mkdir(parents=True, exist_ok=True)
        text = "\n".join(json.dumps(event, ensure_ascii=False) for event in events)
        if newline and text:
            text += "\n"
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)

    def ingest(self):
        return self.app.journal.ingest_ledger(self.app.components.history_actions.resolve)

    def session_seconds(self):
        with self.app.journal.db() as db:
            return {day: seconds for day, seconds in
                    db.execute("SELECT day, SUM(seconds) FROM sessions GROUP BY day")}

    def progress_row(self, path):
        with self.app.journal.db() as db:
            return db.execute("SELECT updated, position, duration, finished FROM progress WHERE path=?",
                              (normalize_key(path),)).fetchone()

    def test_ledger_counts_sessions_from_mpv_and_splits_midnight(self):
        app = self.app
        today = date.today()
        yesterday = today - timedelta(days=1)
        started_late = datetime.combine(yesterday, dtime(23, 50)).timestamp()
        started_day = datetime.combine(yesterday, dtime(12, 0)).timestamp()
        now = time.time()
        events = [
            self.event("sess-a", self.paths[0], {yesterday.isoformat(): 40.0, today.isoformat(): 20.0},
                       started=started_late, at=now, position=123.0, duration=500.0),
            self.event("sess-b", self.paths[1], {yesterday.isoformat(): 125.5},
                       started=started_day, at=now - 5, position=495.0, duration=500.0, finished=True),
        ]
        self.append_ledger(events)
        self.assertTrue(self.ingest())
        self.assertEqual(self.session_seconds(), {yesterday.isoformat(): 165.5, today.isoformat(): 20.0})
        with app.journal.db() as db:
            rows = db.execute("SELECT day, source_id, started, seconds, finished FROM sessions").fetchall()
            self.assertEqual(len(rows), 3)
            sources = {row[1] for row in rows}
            self.assertIn(f"lua:sess-a|{yesterday.isoformat()}", sources)
            self.assertIn(f"lua:sess-a|{today.isoformat()}", sources)
            midnight = next(row for row in rows if row[1] == f"lua:sess-a|{today.isoformat()}")
            self.assertEqual(datetime.fromtimestamp(midnight[2]).date(), today)
            self.assertAlmostEqual(midnight[3], 20.0)
            self.assertFalse(midnight[4])
            finished = next(row for row in rows if row[1] == f"lua:sess-b|{yesterday.isoformat()}")
            self.assertEqual(finished[4], 1)

        stats = app.statistics
        self.assertEqual(stats["days"], 2)
        self.assertEqual(stats["total"], "3 мин")
        self.assertEqual(stats["completed"], 1)
        calendar = {cell["label"]: cell for cell in stats["calendar"]}
        self.assertEqual(calendar[today.strftime("%d.%m.%Y")]["time"], "20 с")
        self.assertEqual(calendar[yesterday.strftime("%d.%m.%Y")]["time"], "2 мин")
        history = app.history["rows"]
        self.assertEqual(len(history), 3)
        self.assertTrue(all(row["title"] and row["label"] for row in history))
        progress = self.progress_row(self.paths[0])
        self.assertEqual((progress[1], progress[2], progress[3]), (123.0, 500.0, 0))
        self.assertEqual(self.progress_row(self.paths[1])[3], 1)
        self.assertFalse(self.ingest())
        self.assertEqual(self.session_seconds(), {yesterday.isoformat(): 165.5, today.isoformat(): 20.0})

    def test_full_watches_count_sessions_across_days_and_episode_replays(self):
        app = self.app
        today = date.today()
        yesterday = today - timedelta(days=1)
        now = time.time()
        days = {today.isoformat(): 15}
        first = self.event("split", self.paths[0], {**days, yesterday.isoformat(): 60},
                           started=datetime.combine(yesterday, dtime(23, 59)).timestamp(), at=now, finished=True)
        replay = self.event("again", self.paths[0], days, started=now, at=now, finished=True)
        partial = self.event("partial", self.paths[1], days, started=now, at=now, position=100)
        self.append_ledger([first, replay, partial, first, replay])
        self.assertTrue(self.ingest())
        app.components.scans.reload()
        key = app.libraryCard(0)["id"]
        app.openShow(key)
        self.assertEqual(app.selectedEpisode(0, 0)["playCount"], 2)
        self.assertEqual(app.selectedOverview["playCount"], 0)
        app.markProgress(key, "", -1, True)
        self.assertEqual(app.selectedOverview["playCount"], 0)
        for i in (1, 2):
            self.append_ledger([dict(partial, id=f"finish-{i}", finished=True)])
            self.assertTrue(app.journal.ingest_ledger(app.components.history_actions.resolve, progress=False))
            app.components.scans.reload()
            self.assertEqual(app.selectedOverview["playCount"], i)
        app.markProgress(key, "", -1, False)
        self.assertEqual(self.open().libraryCard(0)["playCount"], 2)

    def test_history_removal_preserves_progress_and_blocks_ledger_replay(self):
        app = self.app
        now = time.time()
        events = [self.event(str(i), path, {"2024-05-01": 40, "2024-05-02": 10},
                             started=now-60, at=now, finished=True) for i, path in enumerate(self.paths)]
        self.append_ledger(events)
        self.ingest()
        app.components.scans.reload()
        self.assertEqual(app.libraryCard(0)["playCount"], 1)
        row = app.history["rows"][0]
        self.assertFalse(app.journal.remove_history(row["key"], "wrong", True))
        app.removeHistory(row["key"], row["historySeries"], False)
        self.assertEqual(len(app.history["rows"]), 3)
        self.append_ledger(events)
        self.ingest()
        self.assertEqual(len(app.history["rows"]), 3)
        progress = self.progress_row(self.paths[0])
        with app.journal.db() as db:
            db.execute("INSERT INTO sessions(path,series,title,day,started,seconds) VALUES(?,?,?,?,?,?)",
                       ("other", "unrelated", row["title"], "2024-04-01", now, 10))
        row = app.history["rows"][0]
        app.removeHistory(row["key"], row["historySeries"], True)
        self.assertEqual(app.libraryCard(0)["playCount"], 0)
        self.assertEqual(self.progress_row(self.paths[0]), progress)
        self.append_ledger(events)
        self.ingest()
        self.assertEqual([r["series"] for r in app.history["rows"]], ["unrelated"])
        self.append_ledger([dict(events[0], id="fresh")])
        self.ingest()
        self.assertEqual(len(app.history["rows"]), 3)

    def test_movie_watches_from_local_samples_survive_relink(self):
        app = self.app
        video = self.root / "Films" / "Example.mkv"
        video.parent.mkdir()
        video.write_bytes(b"synthetic footage")
        self.assertEqual(app.saveLibraryFolders([dict(path=str(video.parent), kind="movie")]), "")
        hit = app.components.catalog.playable[normalize_key(video)]
        raw = dict(default_state(), path=str(video), connected=True, idle=False, duration=500, paused=False)
        for start in (100, 495, 495):
            for t in range(4):
                app.journal.sample(dict(raw, position=start + t), hit, "Example", now=t)
                app.journal.flush()
            app.journal.sample(default_state(), None, "", now=4)
        video.rename(video.with_name("Moved.mkv"))
        app.components.scans.reload(True)
        self.assertEqual(app.libraryCard(0)["playCount"], 2)

    def test_late_ledger_and_saved_picks_survive_an_episode_move(self):
        from recommendations import parse_cards
        app = self.app
        episode = Path(self.paths[0])
        episode.write_bytes(b"synthetic footage")
        app.components.scans.reload(True)
        key = app.libraryCard(0)["id"]
        app.tmdb.cached = lambda show: dict(title="Test", year=2019)
        app.tmdb.cache.generation += 1
        app.components.scans.reload(True)
        api = app.recommendations
        api.cards = parse_cards(json.dumps([dict(title="Test", year=2019, kind="series",
            format="tv", synopsis="Synopsis", why="Character growth")]))
        api.setSaved(api.cards[0]["key"], True)
        self.assertEqual(api.libraryReasons[key], "Character growth")
        self.assertTrue(api.saveTitleNote(key, "Cinematography"))
        app.journal.save("collections", {"Selected": [key]})
        app.journal.save("tracks/" + key, {"audio": {"id": 2}})
        now = time.time()
        self.append_ledger([self.event("session", str(episode), {date.today().isoformat(): 90},
                                       started=now - 90, at=now, position=90)])
        renamed = episode.with_name("Episode.S01E01.mkv")
        episode.rename(renamed)
        app = self.open()
        app.journal.ingest_ledger(app.components.history_actions.resolve)
        app.components.scans.reload(True)
        self.assertEqual(app.components.catalog.resume_target(str(renamed))[0], 90)
        self.assertEqual(app.annualReport(date.today().year)["top"][0]["key"], key)
        self.assertEqual(app.journal.options["collections"]["Selected"], [key])
        self.assertEqual(app.journal.options["tracks/" + key]["audio"]["id"], 2)
        app.recommendations.load()
        self.assertEqual(app.recommendations.state["titleNotes"][key], "Cinematography")
        self.assertEqual(app.recommendations.libraryReasons[key], "Character growth")

    def test_ledger_and_samples_honor_resume_threshold(self):
        app = self.app
        path = self.paths[0]
        now = time.time()
        day = date.today().isoformat()
        app.settings["end_threshold_seconds"] = 0
        event = self.event("partial", path, {day: 98}, started=now-98, at=now,
                           position=98, duration=100)
        self.append_ledger([event, dict(event, id="lua", finished=True, eof=False),
                            dict(event, id="legacy", finished=True)])
        self.ingest()
        app.components.scans.reload()
        self.assertEqual(app.components.catalog.resume_target(path)[0], 98)
        self.assertFalse(app.journal.play_counts())
        hit = app.components.catalog.playable[normalize_key(path)]
        raw = dict(default_state(), path=path, connected=True, idle=False, duration=100)
        for tick in range(3):
            app.journal.sample(dict(raw, position=96+tick), hit, "Synthetic", now=tick)
        app.journal.flush()
        self.assertFalse(app.journal.play_counts())
        app.settings["end_threshold_seconds"] = 20
        self.append_ledger([dict(event, id="early", position=82, at=now+1)])
        self.ingest()
        app.components.scans.reload()
        self.assertEqual(app.components.catalog.resume_target(path)[0], 0)
        self.assertFalse(app.journal.play_counts())
        self.append_ledger([dict(event, id="end", eof=True, at=now+2)])
        self.ingest()
        self.assertEqual(app.journal.play_counts()[normalize_key(path)], 1)

    def test_outro_correction_completes_only_the_replaced_play_without_adding_time(self):
        path = self.paths[0]
        now = int(time.time())
        day = date.today().isoformat()
        partial = self.event("current", path, {day: 20}, started=now-20, at=now,
                             position=485, duration=500, extra={"eof": False})
        self.append_ledger([dict(partial, id="older", at=now-60), partial])
        self.ingest()
        self.assertFalse(self.app.journal.play_counts())
        correction = dict(partial, finished=True, outro_complete=True)
        self.append_ledger([correction, correction])
        self.ingest()
        self.assertEqual(self.session_seconds(), {day: 40})
        self.assertEqual(self.progress_row(path)[3], 1)
        reopened = self.open()
        self.assertEqual(reopened.journal.play_counts()[normalize_key(path)], 1)
        self.assertEqual(reopened.components.catalog.resume_target(path)[0], 0)

    def test_final_event_while_episode_is_missing(self):
        path = Path(self.paths[0])
        hidden = path.with_suffix(".offline")
        path.rename(hidden)
        self.app.components.scans.reload(True)
        self.assertNotIn(normalize_key(path), self.app.components.catalog.playable)
        now = time.time()
        day = date.today().isoformat()
        self.append_ledger([self.event("late", str(path), {day: 75}, started=now-75, at=now, finished=True)])
        self.assertTrue(self.ingest())
        hidden.rename(path)
        self.app.components.scans.reload(True)
        self.assertEqual(self.session_seconds(), {day: 75})
        self.assertEqual(self.app.journal.play_counts()[normalize_key(path)], 1)

    def test_partial_lines_replay_and_truncation_are_idempotent(self):
        today = date.today().isoformat()
        base = time.time() - 500
        first = self.event("sess-p", self.paths[0], {today: 12.0}, started=base, at=base + 12, position=12.0)
        self.append_ledger([first])
        self.assertTrue(self.ingest())
        self.assertEqual(self.session_seconds(), {today: 12.0})

        # Wait for the final newline before consuming a partial event.
        second = self.event("sess-p", self.paths[0], {today: 30.0}, started=base,
                            at=base + 30, position=30.0)
        self.append_ledger([second], newline=False)
        self.assertFalse(self.ingest())
        self.assertEqual(self.session_seconds(), {today: 12.0})
        self.append_ledger([], newline=False)
        with open(self.app.journal.ledger_path, "a", encoding="utf-8") as handle:
            handle.write("\n")
        self.assertTrue(self.ingest())
        self.assertEqual(self.session_seconds(), {today: 30.0})  # The counter is cumulative.
        with self.app.journal.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 1)
        self.assertEqual(self.progress_row(self.paths[0])[1], 30.0)

        # Replaying the ledger must not double-count time.
        with self.app.journal.db() as db:
            db.execute("DELETE FROM ledger_state")
        self.assertFalse(self.ingest())
        self.assertEqual(self.session_seconds(), {today: 30.0})

        # A truncated or replaced ledger resets the cursor.
        padded = self.event("sess-big", self.paths[1], {today: 10.0}, started=base,
                            at=base + 10, position=10.0, extra={"pad": "x" * 2048})
        self.append_ledger([padded])
        self.assertTrue(self.ingest())
        self.assertEqual(self.session_seconds(), {today: 40.0})
        replacement = self.event("sess-new", self.paths[1], {today: 5.0}, started=base + 40,
                                 at=base + 45, position=15.0)
        self.app.journal.ledger_path.write_text(json.dumps(replacement) + "\n", encoding="utf-8")
        self.assertTrue(self.ingest())
        self.assertEqual(self.session_seconds(), {today: 45.0})

        # An in-place rewrite keeps the inode. Detect it from the changed
        # tail so that a longer replacement cannot hide new events.
        rewrite = self.event("sess-rewrite", self.paths[1], {today: 7.0}, started=base + 50,
                             at=base + 57, position=20.0, extra={"pad": "y" * 600})
        self.app.journal.ledger_path.write_text(json.dumps(rewrite) + "\n", encoding="utf-8")
        self.assertTrue(self.ingest())
        self.assertEqual(self.session_seconds(), {today: 52.0})

    def test_unknown_paths_bad_lines_and_feature_flags(self):
        app = self.app
        today = date.today().isoformat()
        now = time.time()
        ledger = app.journal.ledger_path
        ledger.write_text(
            "not json\n"
            + json.dumps(self.event("bad-day", self.paths[0], {"2026-99-99": 10.0}, started=now, at=now)) + "\n"
            + json.dumps(self.event("tiny", self.paths[0], {today: 0.4}, started=now, at=now)) + "\n"
            + json.dumps(self.event("outside", str(self.root / "Other" / "clip.mkv"), {today: 60.0},
                                    started=now, at=now)) + "\n",
            encoding="utf-8",
        )
        self.assertFalse(self.ingest())
        self.assertEqual(self.session_seconds(), {})
        self.assertFalse(self.ingest())  # The cursor already advanced.

        # Progress can advance while history recording is disabled.
        app.settings["features"]["record"] = False
        app.settings["features"]["progress"] = True
        self.append_ledger([self.event("progress-only", self.paths[0], {today: 25.0},
                                       started=now - 60, at=now, position=77.0, finished=True)])
        app.components.history_actions.ingest()
        self.assertEqual(self.session_seconds(), {})
        progress = self.progress_row(self.paths[0])
        self.assertEqual((progress[1], progress[3]), (77.0, 1))

        # Recording a session can leave progress unchanged.
        app.settings["features"]["record"] = True
        app.settings["features"]["progress"] = False
        self.append_ledger([self.event("session-only", self.paths[1], {today: 30.0},
                                       started=now - 90, at=now, position=12.0)])
        app.components.history_actions.ingest()
        self.assertEqual(self.session_seconds(), {today: 30.0})
        self.assertIsNone(self.progress_row(self.paths[1]))

    def test_first_script_flush_straddles_recording_change(self):
        day = date.today().isoformat()
        app = self.app
        app.setFeature("record", False)
        app.setFeature("record", True)
        cutoff = app.journal.options["record_since"]
        event = self.event("split", self.paths[0], {day: 5}, started=cutoff-3, at=cutoff+2,
                           extra={"checkpoints": [[cutoff-1,day,2], [cutoff,day,3], [cutoff+2,day,5]]})
        self.append_ledger([event])
        app = self.open()
        app.components.history_actions.ingest()
        self.assertEqual(self.session_seconds(), {day: 2})
        self.append_ledger([event, dict(event, days={day: 10}, checkpoints=[], at=cutoff+7)])
        app.components.history_actions.ingest()
        self.assertEqual(self.session_seconds(), {day: 7})

    def test_excluded_time_stays_excluded_if_title_is_added_after_playback(self):
        day = date.today().isoformat()
        now = time.time()
        app = self.app
        path = self.root / "Media" / "New" / "New.S01E01.mkv"
        event = self.event("later", str(path), {day: 60}, started=now-60, at=now)
        app.setFeature("record", False)
        self.append_ledger([event])
        app.setFeature("record", True)
        path.parent.mkdir()
        path.touch()
        app.components.scans.reload(True)
        self.assertIn(normalize_key(path), app.components.catalog.playable)
        self.append_ledger([event, dict(event, days={day: 65}, at=now+5)])
        app.components.history_actions.ingest()
        self.assertEqual(self.session_seconds(), {day: 5})

    def test_switch_consumes_every_pending_batch_before_enabling_recording(self):
        day = date.today().isoformat()
        now = time.time()
        app = self.app
        app.setFeature("record", False)
        event = self.event("pending", self.paths[0], {day: 60}, started=now-80, at=now)
        self.append_ledger([{"padding": "x"*1_100_000}, {"padding": "x"*1_100_000}, event])
        app.setFeature("record", True)
        self.append_ledger([dict(event, days={day: 65}, at=now+5)])
        app.components.history_actions.ingest()
        self.assertEqual(self.session_seconds(), {day: 5})

    def test_recording_boundaries_survive_replay_restart_and_multiple_toggles(self):
        day = date.today().isoformat()
        now = time.time()

        def sample(seconds, finished=False):
            return self.event("same", self.paths[0], {day: seconds}, started=now-120,
                              at=now-120+seconds, finished=finished)

        app = self.app
        app.setFeature("record", False)
        self.append_ledger([sample(60, True)])
        app.setFeature("record", True)
        app = self.open()
        self.append_ledger([sample(60, True), sample(65)])
        app.components.history_actions.ingest()
        self.assertEqual(self.session_seconds(), {day: 5})
        self.assertFalse(app.journal.play_counts())
        app.setFeature("record", False)
        self.append_ledger([sample(100)])
        app.components.history_actions.ingest()
        app.setFeature("record", True)
        self.append_ledger([sample(65), sample(103, True)])
        app.components.history_actions.ingest()
        self.assertEqual(self.session_seconds(), {day: 8})
        self.assertEqual(app.journal.play_counts()[normalize_key(self.paths[0])], 1)

    def test_bridge_skips_live_sampling_when_mpv_script_is_active(self):
        app = self.app
        today = date.today().isoformat()
        now = time.time()
        self.append_ledger([self.event("sess-live", self.paths[0], {today: 42.0},
                                       started=now - 50, at=now, position=42.0)])
        raw = dict(default_state(), path=self.paths[0], connected=True, idle=False,
                   paused=False, duration=500.0, position=42.0, watch_time=True)
        app.components.session.raw = raw
        app.components.history_actions.ledger_poll = 0.0

        emitted = []
        app.activityChanged.connect(lambda: emitted.append(True))
        app.components.observer.observe()
        self.assertIsNone(app.journal.current)
        self.assertTrue(emitted)
        self.assertEqual(self.session_seconds(), {today: 42.0})
        self.assertEqual(app.statistics["total"], "42 с")
        self.assertTrue(app.history["rows"])

        # Legacy players without the script still use live sampling.
        raw_old = dict(raw, watch_time=False, position=43.0)
        app.components.session.raw = raw_old
        app.components.history_actions.ledger_poll = time.monotonic()
        app.components.observer.observe()
        self.assertIsNotNone(app.journal.current)
        self.assertEqual(app.journal.current["path"], normalize_key(self.paths[0]))

    def test_playback_index_covers_legacy_segments_and_exact_ids(self):
        journal = self.app.journal
        with journal.db() as db:
            db.executemany("INSERT INTO sessions(source_id,finished) VALUES(?,0)",
                           [("lua:ab|2024-01-01",), ("lua:a|2024-01-01",), ("lua:a|2024-01-02",)])
            sql = "UPDATE sessions SET finished=1 WHERE finished=0 AND playback_id=?"
            plan = db.execute("EXPLAIN QUERY PLAN " + sql, ("lua:a",)).fetchall()
            self.assertIn("sessions_playback", str(plan))
            self.assertEqual(db.execute(sql, ("lua:a",)).rowcount, 2)

    def test_existing_journal_schema_migrates_to_ledger(self):
        import sqlite3
        from journal import Journal

        with tempfile.TemporaryDirectory() as tmp:
            control = Path(tmp) / "control_center"
            control.mkdir(parents=True)
            db = sqlite3.connect(control / "viewing.sqlite3")
            try:
                db.executescript("""
                    CREATE TABLE sessions (id INTEGER PRIMARY KEY, path TEXT, series TEXT,
                        title TEXT, label TEXT, started REAL, seconds REAL, day TEXT, finished INT);
                    INSERT INTO sessions (path, series, title, label, started, seconds, day, finished)
                        VALUES ('d:/old.mkv', 'old', 'Old', 'S01E01', 1766200000, 30, '2025-12-20', 0);
                """)
            finally:
                db.close()
            journal = Journal(str(control))
            with journal.db() as conn:
                columns = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
                self.assertIn("source_id", columns)
                tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                self.assertIn("ledger_state", tables)
                old = conn.execute("SELECT title, seconds FROM sessions WHERE series='old'").fetchone()
                self.assertEqual(old, ("Old", 30))
            today = date.today().isoformat()
            now = time.time()
            journal.ledger_path.write_text(json.dumps(self.event(
                "migrated", "d:/new.mkv", {today: 12.0}, started=now - 20, at=now, position=5.0
            )) + "\n", encoding="utf-8")
            self.assertTrue(journal.ingest_ledger(
                lambda key, event: {"series": "new", "title": "New", "label": "S01E01"}
            ))
            with journal.db() as conn:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0], 2)

    def test_watch_time_lua_assets(self):
        mpv_root = Path(__file__).resolve().parents[2] / "mpv"
        script = mpv_root / "scripts" / "watch_time.lua"
        conf = mpv_root / "script-opts" / "watch_time.conf"
        self.assertTrue(script.is_file())
        self.assertTrue(conf.is_file())
        text = script.read_text(encoding="utf-8")
        for marker in ("file-loaded", "end-file", "shutdown", "user-data/better_mpv/watch_time",
                       "watch_time.jsonl", "paused-for-cache", "flush_interval"):
            self.assertIn(marker, text)
        cfg = conf.read_text(encoding="utf-8")
        self.assertIn("enabled=yes", cfg)
        self.assertIn("flush_interval=5", cfg)

    def test_center_uses_configured_watch_time_ledger_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_dir = root / "config"
            state_dir = root / "state"
            options = config_dir / "script-opts" / "watch_time.conf"
            options.parent.mkdir(parents=True)
            options.write_text("ledger_file=~~state/custom/watch.jsonl\n", encoding="utf-8")

            settings = load_settings(config_dir, state_dir)

            self.assertEqual(settings["watch_time"]["ledger_file"], "~~state/custom/watch.jsonl")
            self.assertEqual(settings["watch_time_file"], str((state_dir / "custom" / "watch.jsonl").resolve()))

    def test_watch_time_script_records_real_mpv_playback(self):
        mpv = os.environ.get("BETTER_MPV_MPV_EXE") or shutil.which("mpv")
        if mpv and Path(mpv).suffix.lower() == ".com":
            gui_exe = Path(mpv).with_suffix(".exe")
            if gui_exe.is_file():
                mpv = str(gui_exe)
        if not mpv or not Path(mpv).is_file():
            self.skipTest("mpv executable unavailable; set BETTER_MPV_MPV_EXE to enable smoke test")

        mpv_root = Path(__file__).resolve().parents[2] / "mpv"
        script = mpv_root / "scripts" / "watch_time.lua"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            media = root / "sample.wav"
            ledger = root / "watch_time.jsonl"
            with wave.open(str(media), "wb") as audio:
                audio.setnchannels(1)
                audio.setsampwidth(2)
                audio.setframerate(8000)
                audio.writeframes(struct.pack("<h", 0) * (8000 * 4))

            result = subprocess.run(
                [mpv, "--no-config", "--no-video", "--ao=null", f"--script={script}",
                 f"--script-opts=watch_time-ledger_file={ledger},watch_time-flush_interval=1",
                 str(media), str(media)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                check=False,
            )

            self.assertEqual(result.returncode, 0)
            events = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
            self.assertTrue(events)
            self.assertTrue(any(event.get("checkpoints") for event in events))
            self.assertEqual(events[-1]["path"], str(media))
            self.assertGreater(events[-1]["total"], 1.0)
            from journal import Journal
            journal = Journal(root, ledger)
            journal.ingest_ledger(lambda *_: dict(series="sample"))
            self.assertEqual(journal.play_counts()[normalize_key(media)], 2)
            self.assertGreater(events[-1]["days"].get(date.today().isoformat(), 0), 1.0)


if __name__ == "__main__":
    unittest.main()
