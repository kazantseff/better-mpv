"""Offline regression tests. All media and cache paths belong to a temporary directory."""
import json
import logging
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bridge
import media
import viewmodel as vm
from config import load_settings, save_library_folders


class LibraryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        app = self.app = bridge.ControlBridge(temp.name, temp.name, logger=logging.getLogger("test"))
        self.addCleanup(app.shutdown)
        app.tmdb._token = lambda: ""
        app.tmdb.prefetch = lambda shows: False
        self.series = self.root / "Series"
        app.settings["library_roots"] = [str(self.series)]
        self.history = Path(app.settings["resume_state_file"])
        self.messages = []
        app.toast.connect(lambda text, kind: self.messages.append(kind))

    def add(self, show="Alpha", name="S01E01.mkv"):
        path = self.series / show / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return path

    def progress(self, path, position=25, duration=100, **extra):
        entry = dict(path=str(path), position=position, duration=duration, updated=5, **extra)
        self.history.write_text(json.dumps({"entries": {"a": entry}}), encoding="utf-8")

    def test_custom_script_paths_and_empty_overrides_keep_their_own_roots(self):
        config, state = self.root / "cfg", self.root / "state"
        options = config / "script-opts"
        options.mkdir(parents=True)
        (options / "intro_skip.conf").write_text(
            "cache_file=\ntoken_file=~~/private/settings\nhelper_path=~~state/helper.py\n", encoding="utf-8"
        )
        (options / "resume_last.conf").write_text("state_file=~~state/progress.json\n", encoding="utf-8")
        settings = load_settings(config, state)
        # Windows TEMP can use an 8.3 alias. Settings return canonical paths.
        config, state = config.resolve(), state.resolve()
        self.assertEqual(settings["intro_cache_file"], str(state / "intro_skip_cache.json"))
        self.assertEqual(settings["intro_token_file"], str(config / "private" / "settings"))
        self.assertEqual(settings["intro_helper_file"], str(state / "helper.py"))
        self.assertEqual(settings["resume_state_file"], str(state / "progress.json"))
        self.assertIsNone(settings["resume_legacy_state_file"])

    def test_scan_reuses_unchanged_titles_and_respects_nested_roots(self):
        series = str(self.series)
        films = str(self.series / "Films")
        self.add("Series A", "S2/E03.mkv")
        self.add("Series A", "E02.mkv")
        self.add("Films", "First.mp4")
        self.add("Films", "Second/Movie.mkv")
        self.add("Films", "Second/Trailer.mkv")
        self.add("Films", "Second/Extras/Behind.mkv")
        self.add("Films", ".hidden.mkv")
        def scan(previous=None):
            return media.scan_library([series, films], previous, {films: "movie"})
        first = scan()
        self.assertEqual([r["episode_count"] for r in first["roots"]], [2, 2])
        self.assertEqual([s["folder"] for s in first["shows"]], ["Series A", "First", "Movie"])
        self.assertIs(scan(first)["shows"], first["shows"])
        self.add("Series A", "S2/E04.mkv")
        changed = scan(first)
        self.assertEqual(changed["episode_count"], 5)
        self.assertIs(changed["shows"][1], first["shows"][1])

    @unittest.skipUnless(os.name == "nt", "Windows paths")
    def test_drive_root_and_network_share_round_trip_without_scanning(self):
        paths = ["X:\\", r"\\sample-server\shows\Подборка #2"]
        rows = [self.app.selectedFolder(self.app.folderUrl(p)) for p in paths]
        save_library_folders(self.app.settings, rows)
        self.assertEqual(load_settings(self.root, self.root)["library_roots"], paths)

    def test_folder_changes_survive_restart_and_preserve_config(self):
        opts = self.root / "script-opts"
        opts.mkdir()
        conf = opts / "resume_last.conf"
        before = "# library_roots=example\r\nmenu_key=F3\r\n"
        after = "; keep me\r\nmax_entries=456"
        conf.write_bytes((before + "library_roots=~~/Series;~~/offline\r\n" + after).encode("utf-8-sig"))
        app = bridge.ControlBridge(str(self.root), str(self.root), logger=logging.getLogger("test"))
        self.addCleanup(app.shutdown)
        app.tmdb.prefetch = lambda shows: False
        self.add()
        app.components.scans.reload(True, True)
        rows = app.configuredFolders()
        self.assertTrue(rows[1]["missing"])
        rows[0]["kind"] = "anime"
        other = self.root / "Коллекция #1" / "Anime"
        (other / "Beta").mkdir(parents=True)
        (other / "Beta" / "01.mp4").touch()
        rows.append({"kind": "series", "path": str(other)})
        self.assertEqual(app.saveLibraryFolders(rows), "")
        self.assertEqual(app.counts["anime"], 1)
        self.assertEqual(app.counts["series"], 1)
        data = conf.read_bytes()
        self.assertTrue(data.startswith((before + "library_roots=~~/Series,~~/offline,").encode("utf-8-sig")))
        self.assertTrue(data.endswith(after.encode()))
        loaded = load_settings(self.root, self.root)
        self.assertEqual(loaded["library_roots"], [r["path"] for r in rows])
        built = media.MediaLibrary(loaded).build()
        self.assertEqual({s["folder"]: s["kind"] for s in built["shows"]}, {"Alpha": "anime", "Beta": "series"})

    def test_invalid_folders_and_failed_write_never_replace_settings(self):
        self.add()
        app = self.app
        rows = app.configuredFolders()
        self.assertEqual(app.saveLibraryFolders(rows), "")
        conf = self.root / "script-opts" / "resume_last.conf"
        original = conf.read_bytes()
        for path in ["relative", "a,b", "a;b", "a\nlibrary_roots=b", str(self.series / ".." / "Series")]:
            self.assertTrue(app.saveLibraryFolders(rows + [{"path": path, "kind": "anime"}]))
        with patch("config.os.replace", side_effect=PermissionError("denied")):
            self.assertIn("denied", app.saveLibraryFolders([]))
        self.assertEqual(conf.read_bytes(), original)
        self.assertEqual(list(conf.parent.iterdir()), [conf])
        self.assertEqual(app.configuredFolders(), rows)
        conf.write_bytes(b"library_roots=~~/external\n")
        self.assertTrue(app.saveLibraryFolders([]))
        self.assertEqual(conf.read_bytes(), b"library_roots=~~/external\n")

    def test_removing_last_folder_keeps_video_and_history(self):
        video = self.add()
        self.progress(video)
        original = self.history.read_bytes()
        self.app.components.scans.reload(True, True)
        self.assertEqual(self.app.saveLibraryFolders([]), "")
        self.assertEqual(self.app.counts["all"], 0)
        self.assertEqual(self.app.libraryRoots, [])
        self.assertEqual(load_settings(self.root, self.root)["library_roots"], [])
        self.assertTrue(video.is_file())
        self.assertEqual(self.history.read_bytes(), original)

    def test_external_movie_deletion_between_launches(self):
        app = self.app
        video = self.add("Film", "Example.mkv").resolve()
        self.progress(video)
        folders = [dict(path=str(video.parent), kind="movie")]
        self.assertEqual(app.saveLibraryFolders(folders), "")
        key = media.show_id_for(video)
        added = app.components.catalog.cards[key]["added"]
        video.unlink()

        # A fresh instance has no in-memory scan to compare against.
        other = bridge.ControlBridge(str(self.root), str(self.root), logger=logging.getLogger("test"))
        self.addCleanup(other.shutdown)
        other.tmdb.prefetch = lambda shows: False
        other.components.scans.reload(True, True)
        other.navigate("movie")
        self.assertEqual([row["id"] for row in other.missingTitles()], [key])
        self.assertEqual(other.components.catalog.cards[key]["added"], added)
        self.assertEqual(other.components.catalog.cards[key]["progress"]["position"], 25)
        self.assertFalse(other.latestCard)
        self.assertEqual(other.storage["rows"], [])
        self.assertEqual(other.components.catalog.snapshot["episode_count"], 0)
        self.assertEqual(other.saveLibraryFolders([]), "")
        self.assertEqual(other.librarySize, 0)
        self.assertEqual(other.saveLibraryFolders(folders), "")
        self.assertEqual(other.librarySize, 1)
        video.touch()
        other.rescan()
        self.assertEqual(other.librarySize, 1)
        self.assertFalse(other.components.catalog.cards[key]["missing"])
        self.assertEqual(other.components.catalog.resume_target(str(video))[0], 25)
        video.unlink()
        other.rescan()
        other.removeMissingTitles([key], False)
        other.rescan()
        self.assertEqual(other.librarySize, 0)

    def test_external_episode_deletions_with_recent_and_storage_disabled(self):
        app = self.app
        app.setFeature("recent", False)
        app.setFeature("storage", False)
        folders = []
        for kind in ("series", "anime"):
            folder = self.root.resolve() / kind / "Sample"
            folder.mkdir(parents=True)
            for season in (1, 2):
                (folder / f"S{season:02}E01.mkv").touch()
            folders.append(dict(path=str(folder.parent), kind=kind))
        self.assertEqual(app.saveLibraryFolders(folders), "")
        for row in folders:
            folder = Path(row["path"]) / "Sample"
            key = media.show_id_for(folder)
            app.markProgress(key, "", 1, True)
            (folder / "S01E01.mkv").unlink()
            app.rescan()
            self.assertFalse(app.components.catalog.cards[key]["missing"])
            self.assertEqual(app.components.catalog.cards[key]["episodeCount"], 2)
            self.assertEqual([s["episodes"][0]["missing"] for s in app.components.catalog.cards[key]["seasons"]], [True, False])
            self.assertEqual(app.components.catalog.cards[key]["primaryPath"], str(folder / "S02E01.mkv"))
            self.assertFalse(app.components.catalog.cards[key]["restartLabel"])
            (folder / "S02E01.mkv").unlink()
            folder.rmdir()
            app.rescan()
            app.navigate(row["kind"])
            self.assertEqual([item["id"] for item in app.missingTitles()], [key])
            self.assertEqual(app.components.catalog.cards[key]["seasonCount"], 2)
            self.assertEqual(app.components.catalog.cards[key]["watchedCount"], 1)
        app.navigate("library")
        self.assertEqual(len(app.missingTitles()), 2)
        app.removeMissingTitles([item["id"] for item in app.missingTitles()], True)
        self.assertEqual(app.librarySize, 0)

    def test_external_deletion_keeps_progress_after_resume_file_rotates(self):
        app = self.app
        video = self.add("Film", "Example.mkv").resolve()
        self.progress(video, position=42)
        self.assertEqual(app.saveLibraryFolders([dict(path=str(video.parent), kind="movie")]), "")
        video.unlink()
        app.rescan()
        self.assertTrue(app.libraryCard(0)["missing"])
        self.history.write_text('{"entries": {}}', encoding="utf-8")
        app.rescan()
        self.assertEqual(app.libraryCard(0)["progress"]["position"], 42)
        video.touch()
        app.rescan()
        self.assertEqual(app.components.catalog.resume_target(str(video))[0], 42)

    def test_partial_deletion_keeps_resume_with_the_original_episode(self):
        app = self.app
        first = self.add("Alpha")
        second = self.add("Alpha", "S01E02.mkv")
        other = self.add("Beta")
        self.progress(first, position=42)
        app.components.scans.reload(True, True)
        first.unlink()
        app.rescan()
        key = media.show_id_for(first.parent)
        self.assertEqual(app.components.catalog.cards[key]["primaryPath"], str(second))
        self.assertFalse(app.components.catalog.cards[key]["restartLabel"])
        self.assertFalse(app.library.contains_path(str(first)))
        self.assertEqual(app.components.catalog.resume_target(str(other))[0], 0)
        self.assertEqual(app.components.catalog.snapshot["episode_count"], 2)
        self.history.write_text('{"entries": {}}', encoding="utf-8")
        first.touch()
        app.rescan()
        self.assertEqual(app.components.catalog.resume_target(str(first))[0], 42)

    def test_missing_episodes_stay_in_order_but_are_skipped_for_playback_and_storage(self):
        app = self.app
        files = [self.add(name=f"S01E{i:02}.mkv").resolve() for i in range(1, 5)]
        key = media.show_id_for(files[0].parent)
        self.assertEqual(app.saveLibraryFolders([dict(path=str(files[0].parents[1]), kind="anime")]), "")
        files[0].unlink()
        files[2].unlink()
        app.rescan()
        episodes = app.components.catalog.cards[key]["seasons"][0]["episodes"]
        self.assertEqual([ep["missing"] for ep in episodes], [True, False, True, False])
        self.assertEqual(app.components.catalog.cards[key]["primaryPath"], str(files[1]))
        self.assertEqual(app.components.status_page.build_status()["library"]["episodeCount"], 2)
        self.assertEqual(app.storage["files"], 2)
        self.assertEqual(app.storage["unavailable"], 0)
        with patch.object(app.components.playback, "start_play") as start:
            app.playShow(key)
            start.assert_called_once_with(str(files[1]), 0, key)
            self.progress(files[1])
            app.rescan()
            app.playShowNext(key)
            start.assert_called_with(str(files[3]), 0, key)
            self.assertEqual(app.components.catalog.playable[media.normalize_key(files[1])]["next"]["path"], str(files[3]))
        for path in files[1::2]:
            app.markProgress(key, str(path), -1, True)
        self.assertFalse(app.latestCard)
        app.navigate("storage")
        deletion = app.prepareDeletion(key)
        self.assertEqual(deletion["files"], [str(path) for path in files[1::2]])
        app.confirmDeletion(deletion["token"])
        self.assertTrue(app.components.catalog.cards[key]["missing"])
        self.assertEqual(app.components.catalog.cards[key]["episodeCount"], 4)

    def test_nested_movie_root_does_not_create_a_missing_series(self):
        app = self.app
        video = self.add().resolve()
        self.progress(video)
        root = dict(path=str(video.parent.parent), kind="series")
        self.assertEqual(app.saveLibraryFolders([root]), "")
        nested = dict(path=str(video.parent), kind="movie")
        self.assertEqual(app.saveLibraryFolders([root, nested]), "")
        self.assertEqual(app.counts["missing"]["library"], 0)
        self.assertEqual(app.librarySize, 1)
        self.assertEqual(app.components.catalog.resume_target(str(video))[0], 25)

    def test_relink_series_keeps_title_history_and_resume_across_renames(self):
        app = self.app
        video = self.add()
        video.write_bytes(b"synthetic first episode")
        other = self.add(name="S01E02.mkv")
        other.write_bytes(b"synthetic second episode")
        self.progress(video)
        app.components.scans.reload(True)
        key = media.show_id_for(video.parent)
        app.journal.rate(key, 9)
        app.journal.mark([dict(path=str(other))], True)
        app.journal.save("tracks/" + key, {"audio": {"id": 2}})
        app.journal.save("matches", {key: "tv:101"})
        with app.journal.db() as db:
            db.execute("INSERT INTO sessions(path,series) VALUES (?,?)", (media.normalize_key(video), key))
        video.parent.rename(self.series / "Renamed")
        new = self.series / "Renamed" / "new.S01E01.mkv"
        (new.parent / video.name).rename(new)
        app.components.scans.reload(True)
        self.assertEqual(list(app.components.catalog.shows), [key])
        self.assertEqual(app.components.catalog.resume_target(str(new))[0], 25)
        self.assertEqual(app.components.catalog.shows[key]["personal_rating"], 9)
        self.assertEqual(app.components.catalog.shows[key]["tmdb_ref"], "tv:101")
        self.assertEqual(app.components.catalog.shows[key]["episode_count"], 2)
        with app.journal.db() as db:
            self.assertEqual(db.execute("SELECT path FROM sessions").fetchone()[0], media.normalize_key(new))
        moved = new.parent / "new.S01E02.mkv"
        (new.parent / other.name).rename(moved)
        app.components.scans.reload(True)
        self.assertEqual(app.components.catalog.shows[key]["episode_count"], 2)
        self.assertTrue(app.components.catalog.shows[key]["episodes"][1]["progress"]["finished"])

    def test_live_episode_owns_reused_path_after_partial_series_move(self):
        app = self.app
        first = self.add()
        first.write_bytes(b"first")
        second = self.add(name="S01E02.mkv")
        second.write_bytes(b"second")
        app.rescan()
        original = app.libraryCard(0)["id"]
        second.unlink()
        first.parent.rename(self.series / "Renamed")
        app.rescan()
        catalog = app.components.catalog
        path = media.normalize_key(second)
        self.assertIn(path, catalog.retained)
        self.add(name=second.name).write_bytes(b"replacement")
        app.rescan()
        replacement = catalog.playable[path]["show"]["id"]
        self.assertNotEqual(original, replacement)
        self.assertNotIn(path, catalog.retained)
        app.markProgress(replacement, str(second), -1, True)
        self.assertTrue(catalog.cards[replacement]["watched"])
        self.assertFalse(catalog.cards[original]["hasProgress"])

    def test_relink_movie_across_roots_and_restart(self):
        app = self.app
        video = self.add()
        video.write_bytes(b"movie")
        self.progress(video)
        new = self.root / "Other" / "Renamed.mkv"
        new.parent.mkdir()
        roots = [dict(path=str(p), kind="movie") for p in (video.parent, new.parent)]
        self.assertEqual(app.saveLibraryFolders(roots), "")
        key = media.show_id_for(video)
        original = app.tmdb.cache_key(app.components.catalog.shows[key])
        video.rename(new)
        app.components.scans.reload(True)
        app = bridge.ControlBridge(str(self.root), str(self.root), logger=logging.getLogger("test"))
        self.addCleanup(app.shutdown)
        app.tmdb.prefetch = lambda shows: False
        with patch("relink.open", side_effect=AssertionError("unchanged video reread")):
            app.components.scans.reload(True)
        self.assertEqual(list(app.components.catalog.shows), [key])
        self.assertEqual(app.tmdb.cache_key(app.components.catalog.shows[key]), original)
        self.assertEqual(app.components.catalog.resume_target(str(new))[0], 25)
        video.write_bytes(b"different movie")
        app.components.scans.reload(True)
        self.assertEqual(len(app.components.catalog.shows), 2)
        self.assertEqual(app.components.catalog.shows[key]["show_dir"], str(new))
        # mpv may still report the old filename even after a different movie takes its place.
        self.assertEqual(app.components.catalog.resume_target(str(video))[0], 0)
        self.assertEqual(app.components.catalog.resume_target(str(new))[0], 25)
        self.history.write_text('{"entries": {}}', encoding="utf-8")
        app.components.scans.reload(True)
        self.assertEqual(app.components.catalog.resume_target(str(new))[0], 25)

    def test_relink_replaces_playable_index_with_fileless_entries(self):
        old = self.add()
        old.write_bytes(b"synthetic footage")
        self.app.journal.save_entry("", "movie", "Synthetic", 0, 0)
        self.app.components.scans.reload(True)
        new = old.with_name("Renamed.S01E01.mkv")
        old.rename(new)
        self.app.components.scans.reload(True)
        self.assertEqual(list(self.app.components.catalog.playable), [media.normalize_key(new)])
        self.assertIsNone(self.app.components.playback.validate_play(str(old), media.show_id_for(old.parent)))

    def test_relink_round_trip_restores_progress(self):
        app = self.app
        video = self.add()
        video.write_bytes(b"synthetic footage")
        self.progress(video)
        app.components.scans.reload(True)
        new = video.with_name("Relocated.S01E01.mkv")
        video.rename(new)
        app.components.scans.reload(True)
        self.history.write_text('{"entries": {}}', encoding="utf-8")
        new.rename(video)
        app.components.scans.reload(True)
        self.assertEqual(app.components.catalog.resume_target(str(video))[0], 25)
        self.assertEqual(app.components.catalog.snapshot["episode_count"], 1)

    def test_relink_does_not_guess_between_duplicate_files(self):
        app = self.app
        video = self.add()
        video.write_bytes(b"same")
        app.components.scans.reload(True)
        video.unlink()
        for name in ("Copy", "Another"):
            self.add(name).write_bytes(b"same")
        app.components.scans.reload(True)
        self.assertTrue(app.components.catalog.shows[media.show_id_for(video.parent)]["missing"])
        self.assertEqual(len(app.components.catalog.shows), 3)

    def test_manual_anime_attaches_once_and_keeps_user_data(self):
        app = self.app
        title = "Synthetic Release (2018)"
        api = app.recommendations
        self.assertFalse(app.saveEntry("", "anime", title, 3, 10, "tv:71", "saved", "Reason"))
        old = app.libraryCard(0)["id"]
        self.assertTrue(api.saveTitleNote(old, "Note"))
        self.assertTrue(app.editCollection("create", "", "Favorites"))
        self.assertTrue(app.editCollection("toggle", "Favorites", old))
        app.followReleases(old, True)
        app.openShow(old)
        app.tmdb.cached = lambda show: dict(tmdb_id=71, title="Перевод", year=2018)
        paths = [self.add("Translated", f"Season 01/S01E0{i}.mkv") for i in (1, 2)]
        paths[0].write_bytes(b"synthetic footage")
        self.assertFalse(app.saveLibraryFolders([dict(path=str(self.series), kind="anime")]))
        # Follow the configured root spelling even when Windows supplies an 8.3 TEMP alias.
        key = media.show_id_for(paths[0].parents[1])
        self.assertEqual(list(app.components.catalog.cards), [key])
        card = app.selectedOverview
        self.assertEqual((card["id"], card["tmdbRef"], card["personalRating"]), (key, "tv:71", 10))
        self.assertEqual((card["watched"], card["watchedCount"], card["playCount"]), (True, 2, 3))
        self.assertFalse(card["fileless"])
        self.assertTrue(card["primaryPath"])
        self.assertEqual(app.storage["files"], 2)
        self.assertFalse(app.history["rows"] or app.counts["continue"])
        self.assertEqual(app.following, [key])
        self.assertEqual(app.collections["Favorites"], [key])
        self.assertEqual(app.journal.library_extras(), ([], {key: 10}))
        api.load()
        self.assertEqual(api.state["titleNotes"][key], "Note")
        self.assertEqual(api.libraryReasons[key], "Reason")
        app.rateTitle(key, 7)
        app.markProgress(key, str(paths[1]), -1, False)
        paths[0].rename(paths[0].with_name("Moved.S01E01.mkv"))
        app = bridge.ControlBridge(str(self.root), str(self.root), logger=logging.getLogger("test"))
        self.addCleanup(app.shutdown)
        app.tmdb.prefetch = lambda shows: False
        app.components.scans.reload(True, True)
        card = app.libraryCard(0)
        self.assertEqual((app.librarySize, card["personalRating"], card["watchedCount"], card["playCount"]),
                         (1, 7, 1, 3))
        app.markProgress(key, "", -1, True)
        later = self.add("Translated", "Season 02/S02E01.mkv")
        app.rescan()
        self.assertEqual(app.libraryCard(0)["watchedCount"], 2)
        self.assertEqual(app.latestCard["primaryPath"], str(later))
        self.assertEqual(app.latestCard["playCount"], 0)

    def test_downloaded_alias_merges_after_metadata_arrives(self):
        app = self.app
        self.assertFalse(app.saveEntry("", "anime", "A Distant Shore", 1, 8, "tv:71"))
        manual = app.components.catalog.shows[app.libraryCard(0)["id"]]
        folder = "Tooi Kishi [WEB-DL 1080p]"
        video = self.add(folder)
        self.assertFalse(app.saveLibraryFolders([dict(path=str(self.series), kind="anime")]))
        self.assertEqual(app.librarySize, 2)
        key = media.show_id_for(video.parent)
        show = app.components.catalog.shows[key]
        app.tmdb._token = lambda: "synthetic"

        def request(url, *args, **kwargs):
            if "/search/tv?" in url:
                return dict(results=[dict(id=71, name="A Distant Shore", original_name="遠い岸")])
            if "/alternative_titles" in url:
                return dict(results=[dict(title="Tooi Kishi")])
            return dict(id=71, name="A Distant Shore", original_name="遠い岸")

        with patch("tmdb.http_json", side_effect=request):
            self.assertIsNotNone(app.tmdb.ensure_show(manual))
            self.assertIsNotNone(app.tmdb.ensure_show(show))
            app.components.scans.refresh_views()
        self.assertEqual(app.librarySize, 1)
        card = app.libraryCard(0)
        self.assertEqual((card["id"], card["tmdbRef"], card["personalRating"]), (key, "tv:71", 8))
        self.assertEqual((card["folder"], card["displayTitle"]), (folder, "A Distant Shore"))
        self.assertTrue(card["watched"] and video.is_file())

    def test_manual_movie_and_season_match_offline_without_overwriting_resume(self):
        app = self.app
        self.assertFalse(app.saveEntry("", "series", "Example Title", 1, 6))
        self.assertFalse(app.saveEntry("", "movie", "Film (2012)", 0, 0, "movie:23"))
        first = self.add("Example.Title.S01.1080p")
        self.add("Example.Title.S01.1080p", "S01E02.mkv")
        self.progress(first)
        movie = self.add("Films", "Film.2012.1080p.mkv")
        self.assertFalse(app.saveLibraryFolders([dict(path=str(self.series), kind="series"),
                                                 dict(path=str(movie.parent), kind="movie")]))
        self.assertEqual(app.librarySize, 2)
        self.assertFalse(app.journal.library_extras()[0])
        self.assertEqual(app.latestCard["watchedCount"], 1)
        self.assertEqual(app.latestCard["progress"]["position"], 25)
        self.assertEqual(app.latestCard["personalRating"], 6)
        card = app.components.catalog.cards[media.show_id_for(movie)]
        self.assertEqual(card["tmdbRef"], "movie:23")
        self.assertFalse(card["watched"] or card["hasProgress"])

    def test_manual_match_rejects_conflicts_and_ambiguous_names(self):
        app = self.app
        for title in ("Same", "Same (2020)", "Remake (2015)", "Choice", "Other Category", "Prefix Only"):
            self.add(title)
        app.rescan()
        self.assertFalse(app.fixMatch(media.show_id_for(self.series / "Choice"), "tv:7"))
        for kind, title, ref in (("series", "Same", ""), ("series", "Remake (2018)", ""),
                                 ("series", "Choice", "tv:8"), ("anime", "Other Category", ""),
                                 ("series", "Prefix", "")):
            self.assertFalse(app.saveEntry("", kind, title, 1, 8, ref))
        app.rescan()
        self.assertEqual(len(app.journal.library_extras()[0]), 5)
        self.assertEqual(app.librarySize, 11)
        self.assertFalse(app.journal.play_counts())

    def test_backlog_moves_with_reason_after_scan_for_each_category(self):
        from recommendations import parse_cards
        app = self.app
        api = app.recommendations
        roots = []
        for i, kind in enumerate(("movie", "series", "anime")):
            title = f"Example {i}"
            media_format = "movie" if kind == "movie" else "tv"
            api.cards = parse_cards(json.dumps([dict(title=title, year=2020, kind=kind,
                format=media_format, synopsis="Synopsis", why=f"Reason {i}")]))
            api.setSaved(api.cards[0]["key"], True)
            root = self.root / kind
            roots.append(dict(path=str(root), kind=kind))
            path = root / (title + ".2020.1080p.mkv" if i == 0 else title + " (2020)/S01E01.mkv")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        self.assertEqual(len(api.backlog), 3)
        notices = []
        app.toast.connect(lambda text, kind: notices.append(text))
        self.assertFalse(app.saveLibraryFolders(roots))
        self.assertTrue(any("3" in text for text in notices))
        restored = app.components.create_recommendations(app)
        self.assertFalse(restored.backlog)
        self.assertEqual(set(restored.libraryReasons.values()), {"Reason 0", "Reason 1", "Reason 2"})
        self.assertEqual(set(restored.libraryReasons), set(app.components.catalog.cards))

    def test_failed_backlog_transfer_can_retry_without_duplicates(self):
        api = self.app.recommendations
        self.assertEqual(api.addManual("movie", "Synthetic", {}), "")
        args = ("", "movie", "Synthetic", 1, 8, "", api.backlog[0]["key"], "Reason")
        with patch.object(api.backlog_store.saved, "save", side_effect=OSError):
            self.assertTrue(self.app.saveEntry(*args))
        self.assertEqual(len(api.backlog), 1)
        self.assertNotIn("success", self.messages)
        self.assertEqual(self.app.journal.library_extras(), ([], {}))
        self.assertEqual(self.app.saveEntry(*args), "")
        self.assertEqual(len(self.app.components.catalog.cards), 1)
        self.assertFalse(api.backlog)
        self.assertEqual(list(api.libraryReasons.values()), ["Reason"])

    def test_backlog_waits_for_confident_playable_match(self):
        from recommendations import library_matches
        card = dict(key="a", title="Example", year=2010, kind="series", tmdbRef="tv:18", why="Good")
        view = dict(id="one", folder="Example", displayTitle="Example", originalTitle="", year=2010,
                    catalogRef="", kind="series")
        for change in (dict(missing=True), dict(fileless=True), dict(catalogRef="tv:21"),
                       dict(year=2008), dict(year=0), dict(kind="movie")):
            self.assertFalse(library_matches([card], [view | change]))
        self.assertFalse(library_matches([card], [view, dict(view, id="two")]))
        translated = dict(view, id="two", displayTitle="Другое название", catalogRef="tv:18")
        self.assertEqual(library_matches([card], [view, translated]), [("a", "two", "Good")])

    def test_retained_movie_survives_restart_and_restores_at_same_path(self):
        app = self.app
        video = self.add("Film", "Example.mkv").resolve()
        self.progress(video, position=100)
        folders = [dict(path=str(video.parent), kind="movie")]
        self.assertEqual(app.saveLibraryFolders(folders), "")
        key = media.show_id_for(video)
        cache_key = app.tmdb.cache_key(app.components.catalog.shows[key])
        poster = app.tmdb.image_dir / "example.jpg"
        poster.parent.mkdir(parents=True, exist_ok=True)
        poster.touch()
        app.tmdb.cache.data["shows"][cache_key] = dict(title="Example title", poster_file=poster.name)
        with app.journal.db() as db:
            db.execute("""INSERT INTO sessions(path, series, title, label, started, seconds, day, finished)
                          VALUES (?, ?, 'Example', 'Movie', 1714923000, 100, '2024-05-05', 1)""",
                       (str(video), key))
        app.navigate("storage")
        app.confirmDeletion(app.prepareDeletion(key)["token"])
        self.assertFalse(video.exists())
        self.assertEqual(app.storage["rows"], [])
        self.assertFalse(app.prepareDeletion(key))
        self.assertEqual(app.components.catalog.snapshot["episode_count"], 0)
        self.assertEqual(app.components.status_page.build_status()["library"]["episodeCount"], 0)
        self.assertEqual(app.components.catalog.cards[key]["posterUrl"], poster.as_uri())
        self.assertEqual(app.components.catalog.cards[key]["displayTitle"], "Example title")
        self.assertTrue(app.history["rows"][0]["available"])
        self.assertTrue(app.history["rows"][0]["finished"])
        self.history.write_text('{"entries": {}}', encoding="utf-8")
        other = bridge.ControlBridge(str(self.root), str(self.root), logger=logging.getLogger("test"))
        self.addCleanup(other.shutdown)
        other.tmdb.prefetch = lambda shows: False
        other.components.scans.reload(True, True)
        other.navigate("library")
        self.assertEqual(other.librarySize, 1)
        self.assertTrue(other.libraryCard(0)["missing"])
        self.assertEqual(other.libraryCard(0)["watchedCount"], 1)
        self.assertFalse(other.library.contains_path(str(video)))
        with patch.object(other.components.playback, "start_play") as start:
            other.playShow(key)
            other.playEpisode(str(video), key, True)
            start.assert_not_called()
            video.touch()
            other.components.scans.reload(True)
            self.assertEqual(other.librarySize, 1)
            self.assertFalse(other.libraryCard(0)["missing"])
            self.assertEqual(other.storage["rows"][0]["key"], key)
            other.playShow(key)
            start.assert_called_once()

    def test_movie_deletion_needs_durable_record(self):
        app = self.app
        video = self.add("Film", "Example.mkv").resolve()
        app.saveLibraryFolders([dict(path=str(video.parent), kind="movie")])
        app.navigate("storage")
        token = app.prepareDeletion(media.show_id_for(video))["token"]
        with patch.object(app.journal.repository, "retain_title", side_effect=sqlite3.OperationalError("locked")):
            app.confirmDeletion(token)
        self.assertTrue(video.is_file())
        self.assertEqual(self.messages[-1], "error")
        self.assertFalse(app.libraryCard(0)["missing"])
        self.assertEqual(len(app.storage["rows"]), 1)
        token = app.prepareDeletion(media.show_id_for(video))["token"]
        with patch.object(Path, "unlink", side_effect=PermissionError("busy")):
            app.confirmDeletion(token)
        self.assertTrue(video.is_file())
        self.assertFalse(app.libraryCard(0)["missing"])
        self.assertEqual(len(app.storage["rows"]), 1)

    def test_removal_keeps_history_by_default_and_rejects_restored_movies(self):
        app = self.app
        video = self.add("Film", "Example.mkv").resolve()
        self.progress(video, position=100)
        app.saveLibraryFolders([dict(path=str(video.parent), kind="movie")])
        key = media.show_id_for(video)
        app.editCollection("create", "", "Samples")
        app.editCollection("toggle", "Samples", key)
        event = dict(id="sample", path=str(video), at=1714923000, started=1714923000,
                     days={"2024-05-05": 100}, finished=True)
        with app.journal.db() as db:
            app.journal.apply_ledger_events(db, [event], app.components.history_actions.resolve, True, True)
        app.navigate("storage")
        app.confirmDeletion(app.prepareDeletion(key)["token"])
        video.touch()
        app.removeMissingTitles([key], True)
        self.assertEqual(self.messages[-1], "error")
        self.assertTrue(video.is_file())
        self.assertFalse(app.components.catalog.cards[key]["missing"])
        self.assertTrue(app.history["rows"])
        app.confirmDeletion(app.prepareDeletion(key)["token"])
        app.removeMissingTitles([key], False)
        self.assertEqual(app.counts["all"], 0)
        self.assertFalse(app.history["rows"][0]["available"])
        self.assertEqual(app.collections["Samples"], [])
        video.touch()
        app.components.scans.reload(True)
        self.assertEqual(app.components.catalog.cards[key]["watchedCount"], 1)
        app.confirmDeletion(app.prepareDeletion(key)["token"])
        app.removeMissingTitles([key], True)
        video.touch()
        app.components.scans.reload(True)
        with app.journal.db() as db:
            app.journal.apply_ledger_events(db, [event], app.components.history_actions.resolve, True, True)
        self.assertEqual(app.history["rows"], [])
        self.assertFalse(app.components.catalog.cards[key]["hasProgress"])

    def test_erased_session_stays_deleted_when_relinked_movie_returns_with_new_id(self):
        app = self.app
        video = self.add("Films", "Clip.mkv").resolve()
        video.write_bytes(b"synthetic film")
        self.assertEqual(app.saveLibraryFolders([dict(path=str(video.parent), kind="movie")]), "")
        moved = video.rename(video.with_name("Moved.mkv"))
        app.rescan()
        key = app.libraryCard(0)["id"]
        event = dict(id="first", path=str(moved), at=1714923000, started=1714923000, days={"2024-05-05": 100})
        resolve = app.components.history_actions.resolve
        with app.journal.db() as db:
            app.journal.apply_ledger_events(db, [event], resolve, True, True)
        self.assertEqual(len(app.history["rows"]), 1)
        moved.unlink()
        app.rescan()
        app.removeMissingTitles([key], True)
        moved.write_bytes(b"synthetic film")
        app.rescan()
        self.assertNotEqual(app.libraryCard(0)["id"], key)
        with app.journal.db() as db:
            app.journal.apply_ledger_events(db, [event, dict(event, id="second")], resolve, True, True)
        self.assertEqual(len(app.history["rows"][0]["sessions"]), 1)

    def test_series_and_anime_restore_and_cleanup(self):
        app = self.app
        folders, titles = [], {}
        for kind in ("series", "anime"):
            folder = self.root.resolve() / kind / ("Example " + kind)
            files = [folder / f"Season {s}" / f"S{s:02}E01.mkv" for s in (1, 2)]
            for path in files:
                path.parent.mkdir(parents=True)
                path.touch()
            titles[kind] = media.show_id_for(folder), files
            folders.append(dict(path=str(folder.parent), kind=kind))
        self.assertEqual(app.saveLibraryFolders(folders), "")
        app.navigate("storage")
        for key, files in titles.values():
            app.markProgress(key, "", 1, True)
            with app.journal.db() as db:
                db.executemany("""INSERT INTO sessions(path, series, title, label, started, seconds, day, finished)
                                  VALUES (?, ?, 'Example', 'Episode', 1714923000, 100, '2024-05-05', 1)""",
                               [(str(path), key) for path in files])
            app.confirmDeletion(app.prepareDeletion(key)["token"])
            self.assertFalse(any(path.exists() for path in files))
        other = bridge.ControlBridge(str(self.root), str(self.root), logger=logging.getLogger("test"))
        self.addCleanup(other.shutdown)
        other.tmdb.prefetch = lambda shows: False
        other.components.scans.reload(True, True)
        self.assertEqual(other.storage["rows"], [])
        self.assertEqual(other.components.status_page.build_status()["library"]["episodeCount"], 0)
        self.assertEqual(len(other.history["rows"]), 4)
        self.assertFalse(other.latestCard)
        for kind, (key, files) in titles.items():
            other.navigate(kind)
            self.assertEqual([row["id"] for row in other.missingTitles()], [key])
            card = other.libraryCard(0)
            self.assertTrue(card["missing"])
            self.assertEqual((card["seasonCount"], card["watchedCount"]), (2, 1))
            with patch.object(other.components.playback, "start_play") as start:
                other.playShow(key)
                other.playShowNext(key)
                other.playEpisode(str(files[0]), key, True)
                start.assert_not_called()
        other.navigate("library")
        self.assertEqual(len(other.missingTitles()), 2)
        key, files = titles["series"]
        files[1].touch()
        other.removeMissingTitles([key], True)
        self.assertFalse(other.components.catalog.cards[key]["missing"])
        self.assertEqual(other.components.catalog.cards[key]["episodeCount"], 2)
        self.assertEqual([s["episodes"][0]["missing"] for s in other.components.catalog.cards[key]["seasons"]], [True, False])
        self.assertEqual(other.storage["rows"][0]["count"], 1)
        other.navigate("storage")
        other.confirmDeletion(other.prepareDeletion(key)["token"])
        self.assertEqual(other.components.catalog.cards[key]["episodeCount"], 2)
        other.removeMissingTitles([key], True)
        self.assertEqual(len(other.history["rows"]), 2)
        other.removeMissingTitles([titles["anime"][0]], False)
        self.assertEqual(other.counts["all"], 0)
        for _, files in titles.values():
            for path in files:
                path.touch()
        other.components.scans.reload(True)
        self.assertEqual(other.components.catalog.cards[key]["watchedCount"], 0)
        self.assertEqual(other.components.catalog.cards[titles["anime"][0]]["watchedCount"], 1)

    def test_ambiguous_move(self):
        self.add("Alpha")
        self.add("Beta")
        self.progress(self.root / "missing" / "S01E01.mkv")
        built = self.app.library.build()
        self.assertEqual(built["progress"]["unresolved"], 1)
        self.assertFalse(any(show["has_progress"] for show in built["shows"]))
        self.progress(self.root / "old" / "Beta" / "S01E01.mkv")
        show = self.app.library.continue_items()[0]
        self.assertEqual(show["folder"], "Beta")

    def test_resolution_is_not_an_episode(self):
        info = media.parse_episode_info(r"X:\Folder\Season 3\Title - 07 [1920x1080].mkv")
        self.assertEqual((info["season"], info["episode"]), (3, 7))
        self.assertEqual(media.parse_episode_info("2x11.mkv")["episode"], 11)

    def test_mixed_season_filenames_keep_playback_order_and_retained_labels(self):
        show = "Silver Coast [WEB-DL 1080p]"
        first = self.add(show, "Other Name - S01E09.mkv")
        second = self.add(show, "Silver Coast 2 - 01 [1080p].mkv")
        self.add(show, "Silver Coast 2 - 02 [1080p].mkv")
        self.progress(first, finished=True)
        self.app.components.scans.reload(True, True)
        key = media.show_id_for(first.parent)
        card = self.app.components.catalog.cards[key]
        self.assertEqual([(s["season"], s["episodeCount"]) for s in card["seasons"]], [(1, 1), (2, 2)])
        self.assertEqual([ep["label"] for ep in card["seasons"][1]["episodes"]], ["S02E01", "S02E02"])
        self.assertEqual(self.app.library.continue_items()[0]["progress"]["resume_path"], str(second))
        second.unlink()
        self.app.rescan()
        retained = self.app.components.catalog.cards[key]["seasons"][1]["episodes"][0]
        self.assertTrue(retained["missing"])
        self.assertEqual(retained["label"], "S02E01")

    def test_bare_season_requires_an_extra_number_after_the_folder_title(self):
        for path, season in [
            ("Harbor/Harbor 03 - 07.mkv", 3),
            ("Harbor 2/Harbor 2 - 07.mkv", None),
            ("Harbor/Elsewhere 2 - 07.mkv", None),
            ("Harbor/Harbor 2025 - 07.mkv", None),
            ("Harbor/Harbor - 07 [1080p].mkv", None),
            ("Harbor/Season 4/Harbor 2 - 07.mkv", 4),
            ("Harbor/Harbor 2 - 07 [S05E07].mkv", 5),
        ]:
            with self.subTest(path=path):
                info = media.parse_episode_info(path)
                self.assertEqual((info["season"], info["episode"]), (season, 7))

    def test_move_prefers_season_over_flat_duplicate(self):
        self.add(name="01.mkv")
        target = self.add(name="S02/01.mkv")
        self.progress(self.root / "Old" / "Alpha" / "Season 2" / "01.mkv")
        show = self.app.library.continue_items()[0]
        self.assertEqual(show["progress"]["active_path"], str(target))

    def test_exact_progress_wins_relocation_ties_in_either_order(self):
        path = self.add()
        direct = dict(path=str(path), updated=5, position=42)
        moved = dict(path=str(self.root / "old" / path.name), updated=5, position=7)
        for pair in ((direct, moved), (moved, direct)):
            self.history.write_text(json.dumps({"entries": dict(enumerate(pair))}), encoding="utf-8")
            self.assertEqual(self.app.library.resume_position_for(str(path)), 42)

    def test_empty_lua_entries_and_null_snapshot(self):
        self.progress(self.add())
        self.app.library.build()
        self.history.write_text("null", encoding="utf-8")
        self.assertEqual(len(self.app.library.continue_items()), 1)
        self.history.write_text('{"entries":[],"legacy_migrated":true}', encoding="utf-8")
        self.assertEqual(media.load_progress_entries(self.app.settings)["source"], "watch_progress")
        self.assertFalse(self.app.library.continue_items())

    def test_window_polling_is_isolated_and_stops_on_shutdown(self):
        app = self.app
        app.components.scans.reload(True, True)
        notifications = []
        app.metaChanged.connect(lambda: notifications.append(app.metaFetching))
        with tempfile.TemporaryDirectory() as root:
            other = bridge.ControlBridge(root, root, logger=logging.getLogger("test"))
            try:
                other.metaChanged.connect(lambda: notifications.append("other"))
                with patch.object(app.tmdb, "is_fetching", return_value=True):
                    app.components.loop.tick()
                self.assertEqual(notifications, [True])
                self.assertFalse(other.metaFetching)
            finally:
                other.shutdown()
        with patch.object(app.tmdb, "is_fetching", return_value=True) as fetching, \
                patch.object(app.components.views, "rebuild") as rebuild:
            app.components.loop.tick()
            fetching.assert_called_once_with()
            self.assertEqual(notifications, [True])
            rebuild.assert_not_called()
            app.shutdown()
            fetching.reset_mock()
            app.components.loop.tick()
            fetching.assert_not_called()

    def test_legacy_changes_trigger_reload(self):
        self.add()
        self.app.components.scans.reload(True, True)
        legacy = Path(self.app.settings["resume_legacy_state_file"])
        legacy.write_text(json.dumps({"path": str(self.add()), "position": 3}), encoding="utf-8")
        with patch.object(self.app.components.scan_state, "schedule") as schedule:
            self.app.components.loop.tick()
            schedule.assert_called_once()

    def test_nonfinite_config_and_bad_countdown(self):
        opts = self.root / "script-opts"
        opts.mkdir()
        (opts / "resume_last.conf").write_text("max_entries=1e999\nend_threshold_seconds=nan")
        settings = load_settings(self.root, self.root)
        self.assertEqual(settings["max_entries"], 300)
        self.assertEqual(settings["end_threshold_seconds"], 5)
        self.app.settings["intro"].update(countdown_ms="invalid")
        self.app.components.scans.reload(True, True)
        self.app.navigate("status")
        self.assertIn("2 с", self.app.status["intro_skip"]["modeLabel"])

    def test_invalid_intro_ranges_do_not_report_success(self):
        path = Path(self.app.settings["intro_cache_file"])
        path.write_text(json.dumps({"episodes": {"aniskip:1:e2": {"intervals": [
            {"start": 60, "end": 10}, {"start": "NaN", "end": 10}, {"end": 15},
            {"start": -1, "end": 1}, {"start": 1, "end": 1}]}}}))
        item = vm.build_intro_entries(media.read_intro_skip_cache(str(path)))[0]
        self.assertFalse(item["found"])

    def test_category_headers_and_pause(self):
        self.add()
        anime = self.root / "Anime"
        self.app.settings["library_roots"].append(str(anime))
        (anime / "Beta").mkdir(parents=True)
        for i in range(2):
            (anime / "Beta" / f"E{i+1}.mkv").touch()
        self.app.components.scans.reload(True, True)
        self.app.navigate("series")
        self.assertIn("1 серия", self.app.headerSubtitle)
        self.app.navigate("anime")
        self.assertIn("2 серии", self.app.headerSubtitle)
        raw = dict(self.app.player_manager.state(), running=True, idle=False, path="clip.mkv")
        self.app.player_manager.state = lambda: dict(raw)
        self.app.components.now_playing.sync()
        self.app.navigate("status")
        raw.update(paused=True)
        self.app.components.now_playing.sync()
        self.assertIn("пауз", self.app.status["player"]["label"])

    def test_partial_percent_does_not_round_to_finished(self):
        self.progress(self.add(), 3593, 3600)
        self.app.components.scans.reload(True, True)
        self.assertEqual(self.app.latestCard["progress"]["percentBar"], 99)
        self.app.openShow(self.app.latestCard["id"])
        self.assertEqual(self.app.selectedEpisode(0, 0)["stateLabel"], "99%")

    def test_long_episode_numbers_and_prefix(self):
        for name, number in [("S02E1001.mkv", 1001), ("E07.mkv", 7), ("EP023.mkv", 23),
                             ("2x1001.mkv", 1001), ("Example - 07 [720].mkv", 7),
                             ("Example [720] - 1001 [hd].mkv", 1001), ("E" + "9"*40 + ".mkv", None)]:
            with self.subTest(name=name):
                self.assertEqual(media.parse_episode_info(name)["episode"], number)

    def test_extra_markers_only_match_separate_words(self):
        names = ["Advanced S01E01.mkv", "Previewing S01E02.mkv"]
        for name in names + ["Example_NCED01.mkv", "[NCOP].mkv", "clean-opening.mp4", "PV2.mkv"]:
            self.add(name=name)
        episodes = self.app.library.build()["shows"][0]["episodes"]
        self.assertEqual([ep["filename"] for ep in episodes], names)

    def test_zero_completion_threshold(self):
        self.app.settings["end_threshold_seconds"] = 0.0
        path = self.add()
        self.progress(path, 98)
        self.app.components.scans.reload(True, True)
        self.assertEqual(self.app.latestCard["progress"]["resumeKind"], "continue")
        self.assertEqual(self.app.components.catalog.resume_target(str(path))[0], 98)
        self.progress(path, 100)
        self.assertTrue(self.app.library.continue_items()[0]["progress"]["finished"])

    def test_directory_refresh_detects_changes(self):
        original = self.add()
        lib = self.app.library
        first = lib.build()["shows"][0]
        lib._raw_time = 0
        self.assertIs(lib.build()["shows"][0], first)
        other = self.add(name="S01E02.mkv")
        lib._raw_time = 0
        self.assertEqual(lib.build()["episode_count"], 2)
        original.unlink()
        moved = other.rename(other.with_name("S02E03.mkv"))
        lib._raw_time = 0
        self.app.components.scans.reload()
        self.assertEqual(self.app.libraryCard(0)["episodeCount"], 3)
        self.assertEqual(self.app.components.catalog.snapshot["episode_count"], 1)
        self.assertEqual(self.app.components.catalog.resume_target(str(other)), (0.0, None))
        self.assertEqual(self.app.components.catalog.resume_target(str(moved))[1]["episode"]["season"], 2)
        moved.unlink()
        lib._raw_time = 0
        self.app.openShow(first["id"])
        self.app.components.scans.reload()
        self.assertEqual(self.app.librarySize, 1)
        self.assertEqual(self.app.page, "show")
        self.assertTrue(self.app.selectedShow["missing"])
        self.assertEqual(self.app.components.catalog.resume_target(str(moved)), (0.0, None))

    def test_same_size_replacement_drops_old_index(self):
        original = self.add()
        self.add("Beta")
        self.app.components.scans.reload(True, True)
        original.unlink()
        self.add("Gamma")
        self.app.library._raw_time = 0
        self.app.components.scans.reload()
        self.assertEqual(self.app.librarySize, 3)
        self.assertEqual(self.app.counts["missing"]["series"], 1)
        self.assertEqual(self.app.components.catalog.snapshot["episode_count"], 2)
        self.assertEqual(self.app.components.catalog.resume_target(str(original)), (0.0, None))

    def test_unknown_duration(self):
        self.progress(self.add(), 120, 0)
        self.app.components.scans.reload(True, True)
        self.assertEqual(self.app.latestCard["progress"]["caption"], "2:00")
        self.assertEqual(self.app.latestCard["progress"]["resumePosition"], 120)

    def test_shutdown_flushes_unwritten_metadata(self):
        cache = self.app.tmdb.cache
        with cache.disk_lock, cache.lock:
            cache.data["shows"]["sample"] = {"title": "Sample"}
            cache.publish_locked("sample")
        self.assertFalse(cache.meta_path.exists())
        self.app.shutdown()
        self.assertEqual(cache._load_meta()["shows"]["sample"]["title"], "Sample")

    def test_update_metadata_for_one_show(self):
        self.add()
        self.add("Beta")
        self.app.components.scans.reload(True, True)
        self.app.enable_async_scans()
        old = self.app.components.catalog.visible_cards[1]
        self.app.tmdb._fetch_metadata = lambda *args: {"title": "Changed"}
        self.app.tmdb.ensure_show({"folder": "Alpha"})
        self.app.components.loop.tick()
        self.assertIs(self.app.components.catalog.visible_cards[0], old)
        self.assertEqual(self.app.libraryCard(1)["displayTitle"], "Changed")
        self.app.tmdb.clear_cache()
        self.app.components.loop.tick()
        self.assertEqual(self.app.libraryCard(0)["displayTitle"], "Alpha")

    def test_bad_progress(self):
        self.progress(self.add(), "NaN", "Infinity")
        self.app.components.scans.reload(True, True)
        self.assertFalse(self.app.libraryError)
        self.assertEqual(self.app.latestCard["progress"]["duration"], 0)

    def test_interrupted_write(self):
        self.progress(self.add())
        self.app.components.scans.reload(True, True)
        self.history.write_text('{"entries":', encoding="utf-8")
        self.app.components.scans.reload()
        self.assertEqual(self.app.counts["continue"], 1)
        self.history.write_text('{"entries":{}}', encoding="utf-8")
        self.app.components.scans.reload()
        self.assertEqual(self.app.counts["continue"], 0)

    def test_malformed_intro_cache(self):
        path = Path(self.app.settings["intro_cache_file"])
        path.write_text(json.dumps({"updated": "bad", "episodes": {
            "aniskip:8:e1": {"intervals": [{"start": "NaN", "end": 45}]}
        }}), encoding="utf-8")
        items = vm.build_intro_entries(media.read_intro_skip_cache(str(path)))
        self.assertEqual(len(items), 1)

    def test_malformed_metadata(self):
        self.add()
        self.app.tmdb.cache.data["shows"]["alpha"] = {"year": "?", "genres": 123}
        self.app.components.scans.reload(True, True)
        self.assertEqual(self.app.libraryCard(0)["displayTitle"], "Alpha")

    def test_file_diagnostics_exclude_exception_contents_and_paths(self):
        from desktop.lifecycle import setup_logger
        logger = setup_logger(str(self.root))
        try:
            try:
                raise OSError("private-file.mkv?token=synthetic-secret")
            except OSError:
                logger.exception("scan failed")
            contents = (self.root / "native.log").read_text(encoding="utf-8")
            self.assertIn("OSError", contents)
            self.assertNotIn("private-file", contents)
            self.assertNotIn("synthetic-secret", contents)
            self.assertNotIn(str(self.root), contents)
        finally:
            for handler in list(logger.handlers):
                logger.removeHandler(handler)
                handler.close()

    def test_failed_cache_clear(self):
        path = Path(self.app.settings["intro_cache_file"])
        path.touch()
        with self.assertLogs("test", level="ERROR"), patch("media.os.remove", side_effect=PermissionError()):
            self.app.clearCache("intro_skip")
        self.assertEqual(self.messages, ["error"])
        self.assertFalse(self.app.cacheBusy)
        self.app.clearCache("intro_skip")
        self.assertEqual(self.messages[-1], "success")
        self.assertFalse(path.exists())

    def test_progress_refresh_is_incremental(self):
        path = self.add()
        self.add("Beta")
        self.progress(path)
        self.app.components.scans.reload(True, True)
        old = self.app.components.catalog.visible_cards[1]
        self.progress(path, 45)
        self.app.components.scans.reload()
        self.assertEqual(self.app.latestCard["progress"]["position"], 45)
        self.assertIs(old, self.app.components.catalog.visible_cards[1])
        self.add("Beta", "S02E01.mkv")
        self.app.components.scans.reload(True)
        self.assertEqual(self.app.libraryCard(1)["episodeCount"], 2)

    def test_navigation_selection_and_search(self):
        self.add()
        self.app.components.scans.reload(True, True)
        self.app.setSearch("alp")
        self.app.openShow(self.app.libraryCard(0)["id"])
        self.assertEqual(self.app.navSection, "library")
        self.app.goBack()
        self.assertEqual(self.app.search, "alp")
        self.app.openShow(self.app.libraryCard(0)["id"])
        self.app.navigate("status")
        self.assertEqual(self.app.selectedShow, {})

    def test_status_tracks_idle_transition(self):
        self.add()
        self.app.components.scans.reload(True, True)
        raw = self.app.player_manager.state()
        raw.update(running=True, connected=True)
        self.app.player_manager.state = lambda: dict(raw)
        self.app.components.now_playing.sync()
        self.app.navigate("status")
        raw.update(idle=False, path="file.mkv")
        self.app.components.now_playing.sync()
        self.assertFalse(self.app.status["player"]["idle"])

    def test_combined_refresh_and_rescan_publish_one_outcome(self):
        components = self.app.components
        for error in ("", "synthetic failure"):
            components.scan_state.refresh_busy = components.scan_state.rescan_busy = True
            self.messages.clear()
            components.scans._finish_requests({"refresh", "rescan"}, error)
            self.assertFalse(self.app.refreshBusy or self.app.rescanBusy)
            self.assertEqual(self.messages, [] if error else ["success"])

    def test_current_season_precedes_progress_then_falls_back_to_season_records(self):
        lookups = self.app.components.views.lookups
        show = dict(id="demo", episodes=[dict(season=1), dict(season=2), dict(season=1)],
                    seasons=[dict(season=4)], progress=dict(active_season=2))
        with patch.object(self.app.tmdb, "request_episode_ratings") as request:
            lookups.request_show_ratings(show)
            request.assert_called_with(show, [2, 1], priority=False)
            self.app.components.session.view["current"] = dict(showId="demo", season=1)
            lookups.request_show_ratings(show)
            request.assert_called_with(show, [1, 2], priority=False)
            show["episodes"] = [None, dict(season="invalid")]
            lookups.request_show_ratings(show)
            request.assert_called_with(show, [4], priority=False)

    def test_no_false_success_after_failed_rescan(self):
        with self.assertLogs("test", level="ERROR"), patch.object(self.app.library, "build", side_effect=OSError("test")):
            self.app.rescan()
        self.assertEqual(self.messages, ["error"])
        self.assertFalse(self.app.rescanBusy)
