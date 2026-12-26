"""Construct domain components independently of the desktop window."""

import tempfile
import unittest
from unittest.mock import Mock

from metadata.cache import MetadataCache
from metadata.episode_cache import EpisodeCache
from metadata.episodes import EpisodeQueue
from metadata.refresh import ShowRefresh
from metadata.models import SeasonRequest


class MetadataCompositionTests(unittest.TestCase):
    def test_invalidation_reaches_both_independent_queues(self):
        with tempfile.TemporaryDirectory() as root:
            cache = MetadataCache({"control_dir": root})
            source = Mock()
            show_queue = ShowRefresh(cache, lambda: "", Mock(), Mock())
            rating_queue = EpisodeQueue(cache, EpisodeCache(cache), source)
            show_queue._queued["demo"] = {"id": "demo"}
            rating_queue._rating_queue["demo", 1] = SeasonRequest(12, (1, 2), "Synthetic")
            self.assertTrue(rating_queue.busy())
            cache.allow_downloads(False)
            self.assertFalse(show_queue._queued)
            self.assertFalse(rating_queue.busy())
            self.assertEqual(cache.cache_epoch, 0)
            cache.clear_cache()
            self.assertEqual(cache.cache_epoch, 1)
            source.fetch.assert_not_called()

    def test_cached_reads_need_no_credentials_or_workers(self):
        with tempfile.TemporaryDirectory() as root:
            cache = MetadataCache({"control_dir": root})
            show = {"id": "demo", "folder": "Demo"}
            cache.data["episode_ratings"][cache.cache_key(show)] = {
                "seasons": {"1": {"episodes": {"1": {"title": "First"}}}}
            }
            self.assertEqual(EpisodeCache(cache).episode_title(show, 1, 1), "First")


class DesktopCompositionTests(unittest.TestCase):
    def test_navigation_cancels_pending_deletion_on_leave(self):
        from desktop.pages import Navigator
        from desktop.state import NavigationState

        location = NavigationState("storage")
        location.pending_deletion = ("synthetic", Mock())
        events = Mock()
        navigation = Navigator(location=location, events=events)
        navigation.change_page("library")
        self.assertIsNone(location.pending_deletion)
        self.assertEqual(location.page, "library")
        events.page_changed.emit.assert_called_once_with()
        events.nav_section_changed.emit.assert_called_once_with()
        navigation.change_page("library")
        events.page_changed.emit.assert_called_once_with()

    def test_command_queue_coalesces_absolute_changes_and_drops_stale_file_actions(self):
        from desktop.state import Lifetime, PlaybackSession, ScanState
        from playback.dispatch import CommandDispatcher
        from playback.state import default_state

        raw = default_state()
        raw["path"] = "synthetic.mp4"
        from views.player import build_player_view
        session = PlaybackSession(raw, build_player_view(raw, {}, None))
        lifetime = Lifetime()
        dispatch = CommandDispatcher(
            player_manager=Mock(), events=Mock(), request_sync=Mock(), logger=Mock(),
            lifetime=lifetime, session=session, scan_state=ScanState(lifetime),
        )
        dispatch.active = True
        dispatch.enqueue_command("volume", {"value": 20})
        dispatch.enqueue_command("volume", {"value": 40})
        dispatch.enqueue_command("seek_by", {"value": 10})
        dispatch.enqueue_command("seek_by", {"value": 10})
        self.assertEqual(len(dispatch.pending), 3)
        self.assertEqual(dispatch.pending[-1][-1], raw["path"])
        dispatch.playback_changed(True, True)
        self.assertEqual(list(dispatch.pending), [("volume", {"value": 40}, None)])
        dispatch.playback_changed(False, True)
        self.assertFalse(dispatch.pending)

    def test_qt_interface_does_not_inherit_domain_logic(self):
        from PySide6.QtCore import QObject
        from bridge import ControlBridge
        from recommendations import Recommendations
        from tmdb import MetadataService

        self.assertEqual(ControlBridge.__bases__, (QObject,))
        self.assertEqual(Recommendations.__bases__, (QObject,))
        self.assertEqual(MetadataService.__bases__, (object,))


class CommandTests(unittest.TestCase):
    def test_disconnect_forgets_boost_speed(self):
        from playback.commands import PlayerCommands

        ipc = Mock()
        ipc.get_property.return_value = 1.25
        commands = PlayerCommands({})
        commands.dispatch(ipc, "boost", {})
        ipc.command.assert_called()
        commands.reset()
        ipc.command.reset_mock()
        commands.dispatch(ipc, "end_boost", {})
        ipc.command.assert_not_called()


class SessionSamplerTests(unittest.TestCase):
    def test_finish_resets_live_state_and_persists_only_moving_time(self):
        from history.sampling import SessionSampler

        persist = Mock(return_value=4)
        sampler = SessionSampler({}, persist)
        episode = {"show": {"id": "test"}, "episode": {"label": "First"}}
        raw = dict(path="synthetic.mkv", connected=True, idle=False, paused=False, duration=40)
        for clock, position in enumerate((0, 1, 25, 26)):
            sampler.sample(dict(raw, position=position), episode, "Synthetic", now=clock)
        self.assertTrue(sampler.finish())
        self.assertFalse(sampler.finish())
        self.assertIsNone(sampler.current)
        self.assertIsNone(sampler.last)
        persist.assert_called_once()
        self.assertEqual(persist.call_args.args[0]["seconds"], 2)


class RecommendationWorkerTests(unittest.TestCase):
    def test_preview_and_submission_share_the_exact_allowlisted_payload(self):
        import json
        from threading import Event
        from chatgpt import Failure
        from recommendations.jobs import RecommendationWorker, RecommendationJob

        profile = Mock()
        profile.read.return_value = {"notes": "Synthetic", "private": "do not export"}
        plan = Mock()
        worker = RecommendationWorker(
            plan=plan, profile=profile, journal=Mock(), tmdb=Mock(),
            cancel=Event(), logger=Mock(), completed=Mock(),
        )
        request = dict(prompt="Synthetic", language="en")
        preview = worker.execute(RecommendationJob(action="preview", **request))
        plan.run.assert_not_called()
        plan.run.side_effect = Failure("network")
        worker.run(RecommendationJob(action="ask", **request))
        payload = plan.run.call_args.args[2]
        submitted = json.loads(payload["input"][0]["content"])
        self.assertNotIn("private", submitted)
        self.assertEqual(json.loads(preview["preview"]), submitted)
        worker.completed.emit.assert_called_once_with({"error": "network", "http": 0})
