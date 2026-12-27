import unittest

from viewmodel import build_player_view, build_progress_model, build_show_view


class ViewTests(unittest.TestCase):
    def test_series_completion_uses_catalog_evidence_without_changing_episode_marks(self):
        import tempfile
        import i18n
        from library.progress import apply_progress
        from library.scanner import normalize_key
        from tmdb import MetadataService

        self.addCleanup(i18n.set_language, i18n.language())
        i18n.set_language("en")
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        reader = MetadataService({"control_dir": temp.name})
        episodes = [dict(id=str(n), path=str(n), filename=str(n), label=f"E{n}", season=1, episode=n)
                    for n in range(1, 4)]
        marks = {normalize_key(ep["path"]): dict(position=60, duration=60, updated=n, finished=True)
                 for n, ep in enumerate(episodes[:2], 1)}

        def build(count):
            season = dict(season=1, episode_count=count, completed_episode_count=0, started_count=0)
            raw = dict(id="sample", folder="Sample", root="", show_dir="", kind="series", seasons=[season],
                       episode_count=count, episodes=episodes[:count])
            return apply_progress(raw, marks, 5, False, dict.fromkeys(marks, 1))

        show = build(2)
        key = reader.cache_key(show)
        for meta in (dict(episodes=8), dict(episodes=2, status="Returning Series"), dict(ongoing=True)):
            with self.subTest(meta=meta):
                reader.cache.data["shows"][key] = meta
                view = build_show_view(show, reader)
                self.assertFalse(view["watched"])
                self.assertEqual((view["playCount"], view["watchedCount"]), (0, 2))
                self.assertTrue(all(ep["finished"] and ep["playCount"] == 1 for ep in view["seasons"][0]["episodes"]))
                progress = view["progress"]
                self.assertTrue(progress["finished"])
                self.assertFalse(progress["barGreen"])
                self.assertEqual(progress["remainingLabel"], "2/8" if meta.get("episodes") == 8 else "")
                self.assertEqual(progress["percentBar"], 25 if meta.get("episodes") == 8 else 0)
                for field in ("caption", "cardStatus", "statusLine"):
                    self.assertIn("In progress", progress[field])
                self.assertEqual((progress["primaryPath"], progress["nextPath"]), ("2", ""))
                self.assertFalse(show["can_continue"])
                self.assertFalse(build_show_view(dict(show, kind="anime"), reader)["watched"])
        added = build(3)
        self.assertTrue(added["can_continue"])
        self.assertEqual(build_show_view(added, reader)["progress"]["primaryPath"], "3")
        for record in (dict(show, kind="movie"), dict(show, kind="anime", tmdb_ref="movie:5"),
                       dict(show, fileless=True, is_watched=True)):
            reader.cache.data["shows"][reader.cache_key(record)] = dict(ongoing=True, episodes=8)
            self.assertTrue(build_show_view(record, reader)["watched"])
        for meta in ({}, dict(episodes=2, status="Ended"), dict(episodes=2, status="Canceled"),
                     dict(episodes="invalid", ongoing="false", status=[])):
            reader.cache.data["shows"][key] = meta
            view = build_show_view(show, reader)
            self.assertTrue(view["watched"])
            self.assertEqual(view["playCount"], 1)
            self.assertIn("Finale", view["progress"]["cardStatus"])

    def test_library_and_player_keep_the_same_fields_when_one_cache_read_fails(self):
        from unittest.mock import Mock

        reader = Mock()
        reader.cached.return_value = reader.poster_file.return_value = reader.backdrop_file.return_value = None
        reader.episode_title.return_value = "First"
        reader.still_file.side_effect = OSError()
        reader.episode_rating.return_value = dict(rating=8.1, votes=12)
        episode = dict(id="1", path="test", season=1, episode=1, label="E01", filename="test")
        show = dict(id="demo", folder="Demo", episodes=[episode], seasons=[dict(season=1)])
        index = {"test": dict(show=show, episode=episode)}
        view = build_show_view(show, reader)["seasons"][0]["episodes"][0]
        current = build_player_view(dict(path="test", running=True), index, reader)["current"]
        for item in (view, current):
            self.assertEqual(item["episodeTitle"], "First")
            self.assertEqual(item["stillUrl"], "")
            self.assertEqual((item["ratingText"], item["ratingVotes"]), ("8.1", 12))

    def test_skip_prompt_during_playback(self):
        raw = dict(running=True, path="sample.mkv", intro_skip_active=True, intro_skip_kind="opening")
        player = build_player_view(raw, {}, None)
        self.assertTrue(player["skipActive"])
        self.assertTrue(player["skipText"])

    def test_grouping_preserves_season_order_and_skips_missing_start(self):
        episodes = [
            dict(
                id=str(n),
                path=str(n),
                filename=str(n),
                label=str(n),
                season=season,
                episode=n,
                missing=n == 1,
            )
            for n, season in enumerate([2, 1, 2], 1)
        ]
        show = dict(id="demo", episodes=episodes, seasons=[dict(season=n) for n in (1, 2, 3)])
        view = build_show_view(show, None)
        self.assertEqual(
            [[item["path"] for item in season["episodes"]] for season in view["seasons"]],
            [["2"], ["1", "3"], []],
        )
        self.assertEqual(view["primaryPath"], "2")

    def test_partial_percent_is_consistent_across_episode_resume_and_next(self):
        from viewmodel import build_episode_view

        for fraction, expected in ((-0.1, 0), (0.25, 25), (0.999, 99), (1.1, 99)):
            with self.subTest(fraction=fraction):
                mark = dict(position=999, duration=1000, percent=fraction, finished=False)
                episode = dict(id="1", path="b", filename="b", label="E1", progress=mark)
                active = dict(active_label="E1", active_path="b", resume_kind="continue", resume_path="b", **mark)
                following = dict(active_label="E0", active_path="a", resume_kind="next", resume_path="b",
                                 next_path="b", next_label="E1", finished=True)
                self.assertEqual(build_episode_view(episode, 0)["percentInt"], expected)
                for progress in (active, following):
                    model = build_progress_model(dict(progress=progress, episodes=[episode]))
                    self.assertEqual(model["percentBar"], expected)
                    self.assertFalse(model["barGreen"])

    def test_just_started_next_episode_never_displays_completed(self):
        progress = dict(
            active_label="one",
            active_path="a",
            next_path="b",
            next_label="two",
            resume_kind="next",
            resume_path="b",
            finished=True,
        )
        episode = dict(path="b", progress=dict(position=1, duration=3600, percent=1 / 3600))
        model = build_progress_model(dict(progress=progress, episodes=[episode]))
        self.assertEqual(model["percentBar"], 0)
        self.assertFalse(model["barGreen"])
