import json
import logging
from pathlib import Path
import tempfile
import time
import unittest

from bridge import ControlBridge
from playback.controls import match_track, preference
from media import normalize_key
from player import default_state


class PersonalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.paths = []
        for name in ("Test.S01E01.1080p", "Test.S01E02.720p", "Test.S02E01.2160p"):
            path = self.root / "Media" / "Test" / (name + ".mkv")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
            self.paths.append(str(path))
        self.app = self.open()
        self.key = self.app.libraryCard(0)["id"]

    def open(self):
        app = ControlBridge(str(self.root), str(self.root), logger=logging.getLogger("test"))
        self.addCleanup(app.shutdown)
        app.settings["library_roots"] = [str(self.root / "Media")]
        app.tmdb.prefetch = lambda shows: False
        app.tmdb.cached = lambda show: dict(genres=["Test genre"], year=2019, rating=8.5)
        app.components.scans.reload(True, True)
        return app

    def test_annual_report_groups_series_and_limits_streak_to_selected_year(self):
        app = self.app
        key = self.key
        self.assertEqual(app.recordedYears, [])
        self.assertFalse(app.annualReport(2024))
        with app.journal.db() as db:
            db.executemany("""INSERT INTO sessions(day,series,title,path,seconds,finished)
                              VALUES (?,?,?,?,?,?)""", [
                ("2023-12-31", key, "Series", "old", 7200, 1),
                ("2024-01-01", key, "Series", "ep1", 600, 1),
                ("2024-01-02", key, "Series", "EP1", 600, 1),
                ("2024-02-28", key, "Series", "ep2", 900, 0),
                ("2024-02-29", key, "Series", "ep2", 1200, 1),
                ("2024-03-01", "gone", "Archive", "other", 300, 0),
                ("2025-01-01", key, "Series", "new", 0, 0),
            ])
        report = app.annualReport(2024)
        self.assertEqual(app.recordedYears, [2024, 2023])
        self.assertEqual((report["streak"], report["days"], report["count"]), (3, 5, 2))
        self.assertEqual(report["completed"], 2)
        self.assertEqual(report["peak"], "29.02.2024")
        self.assertEqual(report["bestMonth"], 2)
        self.assertEqual(report["months"][1]["fraction"], 1)
        self.assertEqual(report["genres"], ["Test genre"])
        self.assertEqual(report["top"][0]["key"], key)
        self.assertEqual(report["top"][1]["title"], "Archive")
        self.assertFalse(report["top"][1]["available"])

    def test_statistics_cache_tracks_session_changes_only(self):
        journal = self.app.journal
        reports = journal.reports
        self.assertEqual(self.app.statistics["days"], 0)
        totals = reports._cache["totals"]
        journal.save("example", True)
        self.assertEqual(self.app.statistics["days"], 0)
        self.assertIs(reports._cache["totals"], totals)
        with journal.db() as db:
            db.execute("INSERT INTO sessions(day,series,title,seconds) VALUES('2024-01-10','k','A',12)")
        self.assertEqual(self.app.statistics["days"], 1)
        with journal.db() as db:
            db.execute("UPDATE sessions SET seconds=22")
        self.assertIn("22", self.app.statistics["total"])
        with journal.db() as db:
            db.execute("DELETE FROM sessions")
        self.assertEqual(self.app.statistics["days"], 0)

    def test_history_reuses_coordinates_across_progress_updates(self):
        app = self.app
        app.history
        locations = app.journal.reports._locations
        self.assertIn(normalize_key(self.paths[0]), locations)
        app.components.scans.reload()
        app.history
        self.assertIs(app.journal.reports._locations, locations)
        app.components.scans.reload(True)
        app.history
        self.assertIsNot(app.journal.reports._locations, locations)

    def test_existing_fileless_entries_upgrade_in_place(self):
        import sqlite3
        from contextlib import closing
        from journal import Journal
        folder = self.root / "legacy"
        folder.mkdir()
        with closing(sqlite3.connect(folder / "viewing.sqlite3")) as db, db:
            db.execute("CREATE TABLE library_entries (id TEXT PRIMARY KEY, kind TEXT, title TEXT, "
                       "added REAL, watched INTEGER, UNIQUE(kind, title COLLATE NOCASE))")
            db.execute("INSERT INTO library_entries VALUES ('sample','series','Early title',10,1)")
        journal = Journal(folder)
        self.assertEqual(journal.library_extras()[0], [("sample", "series", "Early title", 10, 1, "")])
        journal.save_entry("sample", "series", "Early title", True, 6, "tv:15")
        rows, ratings = Journal(folder).library_extras()
        self.assertEqual(rows[0][-1], "tv:15")
        self.assertEqual(ratings, {"sample": 6})

    def test_fileless_localized_titles_keep_search_text_and_selected_release(self):
        import i18n
        self.addCleanup(i18n.set_language, "ru")
        app = self.app
        self.assertTrue(app.saveEntry("", "movie", "Invalid", False, 0, "tv:101"))
        app.saveEntry("", "movie", "Chosen (2003)", True, 9, "movie:101")
        app.saveEntry("", "movie", "Typed name", False, 0)
        app = self.open()
        app.tmdb.cached = lambda show: dict(title="Проба" if app.languageId == "ru" else "Sample")
        app.tmdb.cache.generation += 1
        app.components.scans.reload(True)
        keys = [k for k, v in app.components.catalog.cards.items() if v["fileless"]]
        self.assertEqual([app.components.catalog.cards[k]["displayTitle"] for k in keys], ["Проба"] * 2)
        key = next(k for k in keys if app.components.catalog.cards[k]["tmdbRef"])
        app.openShow(key)
        app.setLanguage("en")
        self.assertEqual(app.selectedOverview["displayTitle"], "Sample")
        self.assertEqual(app.selectedOverview["personalRating"], 9)
        self.assertEqual(app.selectedOverview["tmdbRef"], "movie:101")
        app.setSearch("Typed name")
        self.assertEqual(app.librarySize, 1)
        self.assertEqual(app.libraryCard(0)["displayTitle"], "Sample")
        app.tmdb.cached = lambda show: None
        app.tmdb.cache.generation += 1
        app.components.scans.reload(True)
        self.assertEqual(app.libraryCard(0)["displayTitle"], "Typed name")

    def test_fileless_titles_and_ratings_survive_restart(self):
        from recommendations import viewing
        app = self.app
        app.markProgress(self.key, "", -1, True)
        app.rateTitle(self.key, 2)
        for kind in ("series", "anime", "movie"):
            self.assertEqual(app.saveEntry("", kind, "Title " + kind, kind != "movie",
                                           10 if kind != "movie" else 0), "")
        self.assertTrue(app.saveEntry("", "series", "  TITLE series ", True, 4))
        self.assertTrue(app.saveEntry("", "movie", self.paths[0], True, 5))
        self.assertTrue(app.saveEntry("", "anime", "Invalid", False, 8))
        app = self.open()
        app.navigate("library")
        self.assertEqual(app.librarySize, 4)
        self.assertEqual(app.components.catalog.cards[self.key]["personalRating"], 2)
        self.assertEqual(app.components.catalog.cards[self.key]["rating"], 8.5)
        self.assertEqual(app.components.catalog.cards[self.key]["watchedCount"], 3)
        self.assertFalse(app.missingTitles() or app.history["rows"] or app.counts["continue"])
        self.assertEqual(len(app.storage["rows"]), 1)
        app.setFilter("status", "Просмотрено")
        self.assertEqual(app.librarySize, 3)
        app.setFilter("status", "Не начато")
        self.assertEqual(app.librarySize, 1)
        self.assertEqual(app.libraryCard(0)["kind"], "movie")
        data = viewing(app.journal, app.components.catalog.cards)
        self.assertEqual(len(data["saved_titles"]), 3)
        self.assertEqual(sorted(r["score"] for r in data["personal_ratings"]), [2, 10, 10])
        self.assertNotIn(str(self.root), str(data))
        app.rateTitle(self.key, 0)
        self.assertEqual(app.components.catalog.cards[self.key]["personalRating"], 0)
        app.settings["library_roots"] = []
        app.components.scans.reload(True)
        self.assertEqual(len(app.components.catalog.cards), 3)
        self.assertEqual(app.storage["rows"], [])
        self.assertTrue(all(not v["primaryPath"] and not v["seasons"] for v in app.components.catalog.cards.values()))

    def test_fileless_edit_removal_and_collection_cleanup(self):
        from recommendations import viewing
        app = self.app
        app.saveEntry("", "series", "Sample", True, 8)
        key = next(k for k, v in app.components.catalog.cards.items() if v["fileless"])
        self.assertTrue(app.editCollection("create", "", "Synthetic"))
        self.assertTrue(app.editCollection("toggle", "Synthetic", key))
        self.assertFalse(app.saveEntry(key, "anime", "Renamed", True, 7))
        app.rateTitle(key, 9)
        app.removeEntry(self.key)
        self.assertIn(self.key, app.components.catalog.cards)
        data = viewing(app.journal, app.components.catalog.cards)
        self.assertEqual(data["personal_ratings"][0]["score"], 9)
        self.assertEqual(data["saved_titles"][0]["title"], "Renamed")
        app.removeEntry(key)
        self.assertTrue(app.saveEntry(key, "anime", "Stale", True, 1))
        app = self.open()
        self.assertNotIn(key, app.components.catalog.cards)
        self.assertEqual(app.collections["Synthetic"], [])
        self.assertEqual(app.journal.library_extras(), ([], {}))

    def test_bulk_marks_restart_and_later_player_write(self):
        app = self.app
        app.markProgress(self.key, "", -1, True)
        self.assertEqual(app.counts["continue"], 0)
        app.markProgress(self.key, self.paths[1], -1, False)
        restored = self.open()
        self.assertEqual(restored.latestCard["primaryPath"], self.paths[1])
        self.assertEqual(restored.latestCard["watchedCount"], 2)
        restored.markProgress(self.key, "", 1, False)
        self.assertEqual(restored.latestCard["watchedCount"], 1)
        self.assertFalse(restored.history["rows"])
        self.assertEqual(restored.statistics["days"], 0)
        entry = dict(path=self.paths[0], position=60, duration=600, updated=time.time()+2)
        Path(app.settings["resume_state_file"]).write_text(json.dumps({"entries":{"a":entry}}))
        restored.components.scans.reload()
        self.assertEqual(restored.latestCard["progress"]["position"], 60)

    def test_collections_and_intersection(self):
        app = self.app
        self.assertTrue(app.editCollection("create", "", "Synthetic"))
        self.assertFalse(app.editCollection("create", "", "synthetic"))
        self.assertTrue(app.editCollection("toggle", "Synthetic", self.key))
        app = self.open()
        for field, value in dict(year="2019", genre="Test genre", rating="8+", status="Не начато",
                                 collection="Synthetic").items():
            app.setFilter(field, value)
        self.assertEqual(app.librarySize, 1)
        app.setFilter("quality", "480p")
        self.assertNotIn("quality", app.filters)
        self.assertEqual(app.librarySize, 1)
        self.assertTrue(app.editCollection("rename", "Synthetic", "Other"))
        self.assertEqual(app.filters["collection"], "Other")
        self.assertEqual(app.librarySize, 1)
        app.setFilter("rating", "9+")
        self.assertEqual(app.librarySize, 0)
        self.assertTrue(app.editCollection("delete", "Other", ""))
        self.assertNotIn("collection", app.filters)
        self.assertTrue(all(Path(p).exists() for p in self.paths))

    def test_track_reorder_and_ambiguous_language(self):
        track = dict(type="audio", lang="eng", title="Synthetic", id=2)
        pref = preference(dict(tracks=[track], aid=2), "audio")
        tracks = [dict(track, title="Other"), dict(track, id=1)]
        self.assertEqual(match_track(tracks, "audio", pref), 1)
        tracks[1]["title"] = "Third"
        self.assertIsNone(match_track(tracks, "audio", pref))
        self.assertEqual(match_track([], "sub", {"id":"no"}), "no")

    def test_session_time_pause_seek_stall_and_history(self):
        journal = self.app.journal
        hit = self.app.components.catalog.playable[normalize_key(self.paths[0])]
        raw = dict(default_state(), path=self.paths[0], connected=True, idle=False, duration=500)
        for t, pos, pause in [(0,0,False),(1,1,False),(2,2,False),(3,350,False),(4,351,False),
                              (5,351,True),(30,351,True),(31,351,False),(55,351,False),
                              (56,352,False),(57,353,False)]:
            journal.sample(dict(raw, position=pos, paused=pause), hit, "Synthetic", now=t)
        journal.sample(default_state(), None, "", now=58)
        restored = self.open()
        self.assertEqual(restored.statistics["total"], "4 с")
        self.assertEqual(restored.statistics["days"], 1)
        self.assertEqual(len(restored.history["rows"]), 1)
        self.assertEqual(restored.latestCard["progress"]["position"], 353)
        self.assertEqual(restored.statistics["completed"], 0)

    def test_history_groups_by_recorded_day_and_file_before_paging(self):
        from datetime import datetime
        journal = self.app.journal
        start = datetime(2024, 6, 8, 10, 0).timestamp()
        first, second = self.paths[:2]
        with journal.db() as db:
            db.executemany("""INSERT INTO sessions
                (day,path,series,title,label,started,seconds,finished) VALUES(?,?,?,?,?,?,?,?)""", [
                ("2024-06-07", first, self.key, "Previous", "S01E01", start - 86400, 50, 0),
                ("2024-06-08", first.upper(), self.key, "Старое", "S01E01", start, 21.5, 1),
                ("2024-06-08", second, self.key, "Same", "S01E02", start + 40, 4, 0),
                ("2024-06-08", normalize_key(first), self.key, "Same", "S01E01", start + 65, 40.5, 0),
            ])
        page = journal.history(self.app.components.catalog.cards, 1)
        self.assertTrue(page["more"])
        row, = page["rows"]
        self.assertEqual(row["clock"], "10:00")
        self.assertEqual(row["duration"], "1 мин 2 с")
        self.assertTrue(row["finished"])
        self.assertEqual(row["title"], self.app.components.catalog.cards[self.key]["displayTitle"])
        self.assertEqual([s["clock"] for s in row["sessions"]], ["10:00:00", "10:01:05"])
        self.assertEqual([s["finished"] for s in row["sessions"]], [True, False])
        full = journal.history(self.app.components.catalog.cards, 3)
        self.assertFalse(full["more"])
        self.assertEqual([r["day"] for r in full["rows"]], ["08.06.2024", "08.06.2024", "07.06.2024"])
        self.assertEqual([len(r["sessions"]) for r in full["rows"]], [2, 1, 1])
        self.assertEqual(len({r["key"] for r in full["rows"]}), 3)
        self.assertEqual(full["rows"][0], row)
        self.assertEqual(self.app.statistics["total"], "1 мин")

    def test_movie_scan_metadata_dates_and_storage(self):
        from unittest.mock import patch
        from tmdb import MetadataService
        from config import load_settings
        app = self.app
        folder = self.root / "Films"
        nested = folder / "Nested"
        nested.mkdir(parents=True)
        a = folder / "Synthetic.Title.2009.1080p.mp4"
        b = nested / "Second.mp4"
        a.write_bytes(bytes(1024))
        b.write_bytes(bytes(2048))
        (nested / "trailer.mp4").touch()
        app.saveLibraryFolders([dict(path=str(folder), kind="movie")])
        self.assertEqual(load_settings(self.root,self.root)["library_kinds"][str(folder)], "movie")
        self.assertEqual(app.counts["movie"], 2)
        self.assertEqual(app.counts["series"], 0)
        self.assertEqual(app.storage["total"], "3.0 КБ")
        show = app.components.catalog.playable[normalize_key(a)]["show"]
        self.assertIsNone(app.components.catalog.playable[normalize_key(a)]["next"])
        self.assertNotEqual(app.tmdb.cache_key(show), app.tmdb.cache_key(dict(show,kind="series")))
        service = MetadataService(app.settings)
        service._token = lambda: "offline"
        fake_search = {"results":[dict(id=123,title="Synthetic Title")]}
        details = dict(id=123,title="Localized",original_title="Original", release_date="2009-01-02")
        with patch("tmdb.http_json", side_effect=[fake_search, details]) as get:
            result = service._fetch_metadata(show, 0)
        self.assertEqual(result["title"], "Localized")
        self.assertEqual(result["year"], 2009)
        self.assertIn("/search/movie?", get.call_args_list[0].args[0])
        self.assertIn("primary_release_year=2009", get.call_args_list[0].args[0])
        self.assertIn("/movie/123?", get.call_args_list[1].args[0])
        stamp = show["added"]
        app.components.scans.reload(True)
        self.assertEqual(app.components.catalog.playable[normalize_key(a)]["show"]["added"],stamp)
        app.setFeature("movie", False)
        self.assertEqual(app.librarySize, 0)
        self.assertTrue(a.exists())
        app.setFeature("movie", True)
        self.assertEqual(app.librarySize, 2)

    def test_global_player_volume_applies_before_loading_a_file(self):
        from unittest.mock import Mock
        from player import PlayerError

        app = self.app

        def volume_args():
            return [arg for arg in app.player_manager._build_args("mpv", "test") if arg.startswith("--volume=")]

        self.assertEqual(volume_args(), [])
        for action, request, actual in (("setVolume", 42.5, 42.5), ("adjustVolume", -5, 37.5),
                                        ("setVolume", 150, 125), ("setVolume", 0, 0)):
            ipc = Mock()
            ipc.get_properties.return_value = {"path": self.paths[0], "volume": actual}
            app.player_manager.command = Mock(return_value=app.player_manager._query_state(ipc))
            getattr(app, action)(request)
            self.assertEqual(volume_args(), [f"--volume={actual:g}"])
            app = self.open()
            self.assertEqual(volume_args(), [f"--volume={actual:g}"])
        ipc.get_properties.return_value = {"path": self.paths[1]}
        app.player_manager.command = Mock(return_value=app.player_manager._query_state(ipc))
        app.adjustVolume(5)
        app.player_manager.command = Mock(side_effect=PlayerError("test"))
        app.setVolume(99)
        app = self.open()
        self.assertEqual(volume_args(), ["--volume=0"])
        app.player_manager.extra_args = ["--volume=12"]
        self.assertEqual(volume_args()[-1], "--volume=12")

    def test_old_intro_toggle_does_not_disable_embedded_prompt(self):
        self.app.journal.save("features", {"intro": False, "tracks": False})
        app = self.open()
        self.assertNotIn("intro", app.features)
        self.assertFalse(app.features["tracks"])
        app.player_manager.video_handle = 42
        args = app.player_manager._build_args("test", "test")
        options = next(arg for arg in args if arg.startswith("--script-opts=")).split(",")
        self.assertIn("intro_skip-enabled=yes", options)
        self.assertIn("intro_skip-mode=prompt", options)
        self.assertIn("intro_skip-show_osd=no", options)

    def test_settings_persist_and_disable_recording(self):
        app = self.app
        for flag in ("online", "tracks", "record", "autoScan"):
            app.setFeature(flag, False)
        app.setRewind(10)
        app = self.open()
        self.assertEqual(app.components.preferences.resume_start(24),14)
        self.assertEqual(app.components.preferences.resume_start(2),0)
        app.setFeature("resume", False)
        self.assertEqual(app.components.preferences.resume_start(24),0)
        self.assertFalse(app.features["tracks"])
        self.assertFalse(app.tmdb._downloads)
        new_file = Path(self.paths[0]).parent / "S03E01.mkv"
        new_file.touch()
        app.library.expire_scan()
        app.components.scans.reload()
        self.assertEqual(app.libraryCard(0)["episodeCount"], 3)
        app.components.scans.reload(True)
        self.assertEqual(app.libraryCard(0)["episodeCount"], 4)
        hit = app.components.catalog.playable[normalize_key(self.paths[0])]
        raw = dict(default_state(), path=self.paths[0], connected=True, idle=False, duration=500)
        for t in range(5):
            app.journal.sample(dict(raw,position=t), hit, "Synthetic", now=t)
        app.journal.flush()
        self.assertFalse(app.history["rows"])
        app.components.scans.reload()
        self.assertEqual(app.components.catalog.resume_target(self.paths[0])[0],4)
        app.setFeature("progress", False)
        app.setFeature("record", True)
        for t in range(5,10):
            app.journal.sample(dict(raw,position=t), hit, "Synthetic", now=t)
        app.journal.flush()
        app.components.scans.reload()
        self.assertTrue(app.history["rows"])
        self.assertEqual(app.components.catalog.resume_target(self.paths[0])[0],4)

    def test_autoplay_plan_sleep_and_end(self):
        app = self.app
        commands = []
        app.components.commands.send = lambda action, data: commands.append(data)
        app.components.session.raw.update(path=self.paths[0], idle=False, connected=True, night={})
        app.components.autoplay_actions.update()
        self.assertEqual(commands[-1]["path"], self.paths[1])
        app.components.session.raw["sleep_active"] = True
        app.components.autoplay_actions.update()
        self.assertEqual(commands[-1]["path"], "")
        app.components.session.raw.update(sleep_active=False, path=self.paths[-1])
        app.components.autoplay_actions.update()
        self.assertEqual(commands[-1]["path"], "")
        app.setAutoplay(False)
        self.assertFalse(self.open().autoplay)
