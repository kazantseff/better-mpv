import unittest

from viewmodel import build_player_view, build_progress_model, build_show_view


class ViewTests(unittest.TestCase):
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
