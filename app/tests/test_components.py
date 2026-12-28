"""Construct domain components independently of the desktop window."""

import tempfile
import unittest
from unittest.mock import Mock

from metadata.cache import EpisodeCache, MetadataCache
from metadata.episodes import EpisodeQueue
from metadata.refresh import ShowRefresh
from metadata import SeasonRequest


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
            self.assertEqual(cache.cache_epoch, 1)
            cache.clear_cache()
            self.assertEqual(cache.cache_epoch, 2)
            source.fetch.assert_not_called()

    def test_cached_reads_need_no_credentials_or_workers(self):
        with tempfile.TemporaryDirectory() as root:
            cache = MetadataCache({"control_dir": root})
            show = {"id": "demo", "folder": "Demo"}
            cache.data["episode_ratings"][cache.cache_key(show)] = {
                "seasons": {"1": {"episodes": {"1": {"title": "First"}}}}
            }
            self.assertEqual(EpisodeCache(cache).episode_title(show, 1, 1), "First")


    def test_episode_reads_share_language_fallback_and_reject_boolean_numbers(self):
        from pathlib import Path
        from tmdb import MetadataService

        with tempfile.TemporaryDirectory() as root:
            service = MetadataService({"control_dir": root})
            show = {"id": "demo", "folder": "Demo"}
            key = service.cache_key(show)
            other = service.cache.other_language_key(key)
            image = Path(service.image_dir) / "still.jpg"
            image.parent.mkdir(parents=True, exist_ok=True)
            image.touch()
            record = {"title": "First", "rating": 8.25, "votes": 3, "still": "../still.jpg"}
            seasons = {"1": {"episodes": {"1": record}}}
            service.cache.data["episode_ratings"][other] = {"seasons": seasons}
            self.assertEqual(service.episode_title(show, 1, 1), "First")
            self.assertEqual(service.episode_rating(show, 1, 1)["votes"], 3)
            self.assertEqual(service.still_file(show, 1, 1), image)
            for season, episode in [(True, 1), (1, True), (1, 0), (-1, 1)]:
                self.assertEqual(service.episode_title(show, season, episode), "")
                self.assertIsNone(service.episode_rating(show, season, episode))
                self.assertIsNone(service.still_file(show, season, episode))
            service.cache.data["episode_ratings"][key] = {"seasons": {"1": {"episodes": {}}}}
            self.assertEqual(service.episode_title(show, 1, 1), "")


class DesktopCompositionTests(unittest.TestCase):
    def test_navigation_cancels_pending_deletion_on_leave(self):
        from desktop.navigation import Navigator
        from desktop import NavigationState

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

    def test_open_from_player_returns_to_player_even_from_another_page(self):
        from desktop.navigation import NavigationController, Navigator
        from desktop import NavigationState, ViewState

        location = NavigationState("library")
        state = ViewState(Mock(cards={"demo": {"id": "demo"}}, shows={}), location, Mock(),
                          Mock(view={"current": {"showId": "demo"}}))
        window = Mock()
        navigation = NavigationController(
            state=state, window=window, views=Mock(pages=Navigator(window.events, location)),
            history_actions=Mock(), now_playing=Mock(), status_page=Mock(),
        )
        navigation.open_current_show()
        self.assertEqual((location.page, location.selected_id), ("show", "demo"))
        navigation.go_back()
        self.assertEqual(location.page, "player")
        self.assertIsNone(location.selected_view)
        navigation.now_playing.sync.assert_called_once_with()

    def test_command_queue_coalesces_absolute_changes_and_drops_stale_file_actions(self):
        from desktop import Lifetime, PlaybackSession, ScanState, WindowContext
        from playback.controls import CommandDispatcher
        from playback import default_state

        raw = default_state()
        raw["path"] = "synthetic.mp4"
        from views.player import build_player_view
        session = PlaybackSession(raw, build_player_view(raw, {}, None))
        lifetime = Lifetime()
        dispatch = CommandDispatcher(
            player_manager=Mock(), window=WindowContext(Mock(), Mock(), lifetime),
            request_sync=Mock(), session=session, scan_state=ScanState(lifetime), preferences=Mock(),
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

    def test_forwarded_slots_keep_their_qt_names_types_and_window(self):
        from bridge import ControlBridge

        meta = ControlBridge.staticMetaObject
        for index in range(meta.methodOffset(), meta.methodCount()):
            method = meta.method(index)
            self.assertTrue(hasattr(ControlBridge, bytes(method.name()).decode()))
        for signature, result in [
            ("selectAudio(int)", "void"),
            ("libraryCard(int)", "QVariantMap"),
            ("saveEntry(QString,QString,QString,bool,int,QString)", "QString"),
            ("saveEntry(QString,QString,QString,int,int,QString,QString,QString)", "QString"),
        ]:
            index = meta.indexOfSlot(signature)
            self.assertGreaterEqual(index, meta.methodOffset())
            self.assertEqual(meta.method(index).typeName(), result)
        first, second = Mock(), Mock()
        ControlBridge.selectAudio(first, 2)
        ControlBridge.selectAudio(second, 4)
        first.components.controls.select_audio.assert_called_once_with(2)
        second.components.controls.select_audio.assert_called_once_with(4)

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
        from journal import SessionSampler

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
    def test_only_follow_ups_accept_a_single_bounded_answer(self):
        import json
        from threading import Event
        from chatgpt import Failure
        from recommendations.cards import RecommendationJob, RecommendationWorker, parse_cards

        cards = parse_cards(json.dumps([dict(title="Synthetic", year=2018, kind="movie", format="movie",
                                             synopsis="Story", why="Private explanation")]))
        profile = Mock()
        profile.read.return_value = {"requests": ["Start"], "request_picks": [cards]}
        worker = RecommendationWorker(plan=Mock(), profile=profile, journal=Mock(), tmdb=Mock(),
                                      cancel=Event(), logger=Mock(), completed=Mock())
        job = RecommendationJob(action="ask", prompt="How long is it?", category="movie", conversation_id=3,
                                turns=(("Start", cards),), discussion=(("Which?", "The first one."),))
        worker.plan.run.return_value = '```json\n{"answer":"  About two hours.  "}\n```'
        self.assertEqual(worker.execute(job), dict(answer="About two hours.", prompt=job.prompt, conversation_id=3))
        worker.plan.run.assert_called_once()
        worker.tmdb._token.assert_not_called()
        with self.assertRaisesRegex(Failure, "invalid"):
            worker.execute(RecommendationJob(action="ask", prompt="Start"))
        for bad in ({"answer": "  "}, {"answer": []}, {"answer": "x" * 4001}, {"answer": "Yes", "picks": cards}):
            worker.plan.run.return_value = json.dumps(bad)
            with self.assertRaisesRegex(Failure, "invalid"):
                worker.execute(job)

    def test_preview_and_submission_share_the_exact_allowlisted_payload(self):
        import json
        from threading import Event
        from chatgpt import Failure
        from recommendations.cards import RecommendationWorker, RecommendationJob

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


class ProgressPolicyTests(unittest.TestCase):
    def test_resume_cutoff_and_watch_credit_are_distinct(self):
        from library.progress import completed_watch, resume_finished, resume_position

        for position, duration, cutoff, skip_resume, credited in (
            (88, 100, 15, True, False),
            (96, 100, 15, True, True),
            (99, 100, 0, False, False),
            (100, 100, 0, True, True),
            (98, 0, 5, False, False),
            (7, 10, 5, True, False),
        ):
            with self.subTest(position=position, duration=duration):
                episode = {"progress": dict(position=position, duration=duration)}
                self.assertEqual(resume_finished(position, duration, cutoff, False), skip_resume)
                self.assertEqual(resume_position(episode, cutoff), 0 if skip_resume else position)
                self.assertEqual(completed_watch(position, duration, cutoff), credited)
        self.assertTrue(resume_finished(0, 0, 0, True))

    def test_episode_selection_and_resume_can_be_run_without_a_catalog(self):
        from library.progress import (
            apply_episode_progress, select_active_episode, find_next_episode,
            calculate_resume_target, build_progress_summary,
        )

        source = dict(kind="series", episodes=[
            dict(id=str(index), path=str(index), season=1, label=str(index), episode=index, missing=index == 2)
            for index in range(1, 4)
        ])
        progress = {"1": dict(position=99, duration=100, updated=5, finished=False)}
        episodes = apply_episode_progress(source, progress, 5, False, {"1": 2})
        active = select_active_episode(episodes)
        self.assertEqual(active["watch_count"], 2)
        following = find_next_episode(episodes, active)
        self.assertEqual(following["path"], "3")
        target = calculate_resume_target(active, following, 5)
        self.assertEqual(target, ("3", 0, "next"))
        summary = build_progress_summary(active, following, target, 1)
        self.assertEqual(summary["resume_path"], "3")
        self.assertEqual(summary["finished_count"], 1)
        self.assertNotIn("progress", source["episodes"][0])
