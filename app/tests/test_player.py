import json
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from player import IpcError, MpvIpc, PipeBusyError, PlayerError, PlayerManager, default_state


class PlayerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.player = PlayerManager({"control_dir": tmp.name, "comfort": {"night_filter_label": "test"}})
        self.ipc = MpvIpc("isolated")
        self.ipc._file = Mock()
        self.addCleanup(self.ipc.close)
        self.addCleanup(self.player.shutdown)

    def test_empty_snapshot_has_fresh_track_list_and_idle_defaults(self):
        state = default_state()
        state["tracks"].append({"type": "audio"})
        idle = default_state()
        self.assertEqual(idle["tracks"], [])
        self.assertTrue(idle["idle"])
        self.assertFalse(idle["connected"] or idle["running"])
        self.assertEqual((idle["volume"], idle["speed"], idle["playlist_pos"]), (100, 1, -1))
        self.assertFalse({"embedded", "levels", "delay", "night"} & idle.keys())

    def test_native_video_is_parented_from_first_launch(self):
        self.player.video_handle = 42
        args = self.player._build_args("mpv", "test")
        self.assertIn("--wid=42", args)
        self.assertIn("--fullscreen=no", args)
        self.assertIn("--osc=no", args)
        self.player.video_handle = 0
        with self.assertRaises(PlayerError):
            self.player._build_args("mpv", "test")

    def test_blit_presentation_defaults_to_embedded_video_only(self):
        self.assertNotIn("--d3d11-flip=no", self.player._build_args("mpv", "test"))
        self.player.video_handle = 42
        self.player.extra_args = ["--d3d11-flip=yes"]
        args = self.player._build_args("mpv", "test")
        self.assertLess(args.index("--d3d11-flip=no"), args.index("--d3d11-flip=yes"))

    def test_fragmented_reverse_replies_and_unsolicited_events(self):
        def write(payload):
            requests = [json.loads(line) for line in bytes(payload).splitlines()]
            self.assertEqual(len(requests), 3)
            data = b'{"event":"tick"}\n{"request_id":[]}\ninvalid\n'
            for i, request in reversed(list(enumerate(requests))):
                reply = dict(request_id=request["request_id"], data=i, error="success" if i != 1 else "error")
                data += json.dumps(reply).encode() + b"\n"
            tail = b""
            for offset in range(0, len(data), 7):
                tail = self.ipc._consume(tail, data[offset:offset+7])
            self.assertFalse(tail)
            return len(payload)

        self.ipc._file.write.side_effect = write
        self.assertEqual(self.ipc.get_properties(("a", "b", "c")), {"a": 0, "b": None, "c": 2})
        self.assertFalse(self.ipc._pending)

    def test_timeout_removes_entire_batch(self):
        self.ipc._file.write.side_effect = len
        with self.assertRaises(IpcError):
            self.ipc.get_properties(("path", "duration"), timeout=0.01)
        self.assertFalse(self.ipc._pending)
        self.ipc._consume(b"", b'{"request_id":1,"data":"late"}\n')
        self.assertFalse(self.ipc.closed.is_set())

    def test_close_releases_pending_readers(self):
        def write(payload):
            self.ipc.close()
            return len(payload)
        self.ipc._file.write.side_effect = write
        with self.assertRaises(IpcError):
            self.ipc.get_properties(("path", "duration"))
        self.assertFalse(self.ipc._pending)

    def test_mute_and_unknown_action_routing(self):
        ipc = Mock()
        self.player.commands.dispatch(ipc, "mute_toggle", {})
        ipc.command.assert_called_once_with(["cycle", "mute"])
        with self.assertRaises(PlayerError):
            self.player.commands.dispatch(ipc, "unknown", {})

    def test_temporary_speed_restores_actual_rate(self):
        ipc = Mock()
        ipc.get_property.return_value = 1.375
        for speed in (0.5, 1.375, 3):
            self.player.commands.dispatch(ipc, "speed", {"value": speed})
            ipc.command.assert_called_with(["set_property", "speed", speed])
        for speed in (0, 3.01, float("nan")):
            with self.assertRaises(PlayerError):
                self.player.commands.dispatch(ipc, "speed", {"value": speed})
        self.player.commands.dispatch(ipc, "boost", {})
        ipc.command.assert_called_with(["set_property", "speed", 2])
        self.player.commands.dispatch(ipc, "end_boost", {})
        ipc.command.assert_called_with(["set_property", "speed", 1.375])

    def test_player_snapshot(self):
        values = {"path": "clip.mkv", "time-pos": 0.125, "volume": 0, "playlist-pos": 0,
                  "user-data/better_mpv/sleep_remaining": "nan", "vf": [{"label": "censor_blur"}],
                  "af": [{"label": "test"}], "track-list": [{"type": "video"}, {"type": "sub", "id": 2}]}
        self.ipc.get_properties = Mock(return_value=values)
        state = self.player._query_state(self.ipc)
        self.assertTrue(state["vf_active"] and state["af_night"])
        self.assertEqual(state["sleep_remaining"], 0)
        self.assertEqual(state["playlist_pos"], 0)
        self.assertEqual(state["volume"], 0)
        self.assertEqual(len(state["tracks"]), 1)

    def test_outro_boundary_only_applies_to_the_current_file(self):
        values = {"path": "episode.mkv"}
        self.ipc.get_properties = Mock(return_value=values)
        for marker in (None, [], {"path": "previous.mkv", "finish": 98}, {"path": "episode.mkv", "finish": "nan"}):
            values["user-data/better_mpv/outro"] = marker
            self.assertEqual(self.player._query_state(self.ipc)["outro_end"], 0)

    def test_snapshot_uses_one_batch_and_filters_invalid_track_data(self):
        values = {"path": 10, "filename": False, "media-title": ["invalid"], "aid": 0,
                  "track-list": [None, {"type": "video"}, {"type": "audio", "lang": "en", "selected": 1}]}
        self.ipc.get_properties = Mock(return_value=values)
        snapshot = self.player._query_state(self.ipc)
        names, = self.ipc.get_properties.call_args.args
        self.ipc.get_properties.assert_called_once()
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(values.keys() <= set(names))
        self.assertEqual(snapshot["aid"], 0)
        self.assertTrue(snapshot["idle"])
        self.assertEqual([snapshot[k] for k in ("path", "filename", "media_title")], ["", "", ""])
        self.assertEqual(snapshot["tracks"], [dict(id=None, type="audio", lang="en", title="",
                         selected=True, external=False, default=False, forced=False, codec="")])

    def test_stale_monitor_cannot_overwrite_command(self):
        def poll(ipc):
            self.player._store_state(dict(default_state(), position=45))
            self.player._closed.set()
            return dict(default_state(), position=12)
        self.player._query_state = poll
        self.player._monitor_loop(self.ipc, self.player._generation)
        self.assertEqual(self.player.state()["position"], 45)

    def test_reconnect_failure_never_attaches_partial_player(self):
        self.player.address.write("isolated", 12)
        with patch("player.MpvIpc", return_value=self.ipc), patch.object(self.ipc, "connect"), \
                patch.object(self.player, "_query_state", side_effect=IpcError("gone")):
            self.assertFalse(self.player.try_reconnect())
        self.assertIsNone(self.player._ipc)
        self.assertTrue(self.ipc.closed.is_set())

    def test_closing_embedded_player_stops_only_its_child(self):
        self.player.video_handle = 42
        self.player._ipc = self.ipc
        self.player._process = process = Mock()
        self.ipc.command = Mock()
        self.player.shutdown()
        self.ipc.command.assert_called_once_with(["quit"], timeout=2.0)
        process.wait.assert_called_once()
        self.assertTrue(self.ipc.closed.is_set())

    def test_shutdown_keeps_reconnect_info(self):
        self.player.video_handle = 42
        self.player.address.write("isolated", 12)
        self.player._ipc = self.ipc
        self.player._pipe_path = "isolated"
        self.player.shutdown()
        self.assertEqual(self.player.address.read()["pid"], 12)
        self.ipc._file.write.assert_not_called()

    def test_quit_timeout_keeps_reconnected_player(self):
        self.player._ipc = self.ipc
        self.player._pipe_path = "isolated"
        self.player.address.write("isolated", 12)
        self.player._store_state(dict(default_state(), running=True, connected=True))
        self.ipc.command = Mock(side_effect=IpcError("timeout"))
        with patch.object(self.ipc.closed, "wait", return_value=False), self.assertRaises(PlayerError):
            self.player.quit()
        self.assertTrue(self.player.state()["connected"])
        self.assertEqual(self.player.address.read()["pid"], 12)
        self.assertFalse(self.player._expected_exit)

    def test_quit_waits_for_normal_exit_after_pipe_closes(self):
        self.player._ipc = self.ipc
        process = self.player._process = Mock()
        process.poll.return_value = None
        self.ipc.command = Mock(side_effect=lambda *a, **kw: self.ipc.close())
        self.player.quit()
        process.wait.assert_called_once_with(timeout=2.5)
        process.terminate.assert_not_called()
        self.assertFalse(self.player.state()["running"])

    def test_file_actions_recheck_live_path_before_dispatch(self):
        self.player._ipc = self.ipc
        self.player._store_state(dict(default_state(), path="one.mkv", running=True, idle=False))
        self.ipc.get_property = Mock(return_value="two.mkv")
        self.ipc.command = Mock()
        self.player._refresh_now = Mock()
        for action in ("seek", "audio", "next_episode", "skip_accept"):
            with self.subTest(action=action), self.assertRaises(PlayerError):
                self.player.command(action, {"id": 1})
        self.ipc.command.assert_not_called()
        self.player.command("volume", {"value": 55})
        self.ipc.command.assert_called_once_with(["set_property", "volume", 55])

    def test_volume_steps_are_relative_to_live_mpv_volume(self):
        ipc = Mock()
        for delta in (5, 5, -5):
            self.player.commands.dispatch(ipc, "volume_by", {"delta": delta})
            ipc.command.assert_called_with(["add", "volume", delta])
        self.assertEqual(ipc.command.call_count, 3)

    def test_initial_query_timeout_must_not_spawn_second_player(self):
        self.player.address.write("isolated", 12)
        with patch("player.MpvIpc", return_value=self.ipc), patch.object(self.ipc, "connect"), \
                patch.object(self.player, "_query_state", side_effect=IpcError("busy")), \
                patch("player.resolve_mpv_exe", return_value="mpv"), patch("player.subprocess.Popen") as launch:
            launch.return_value.pid = 13
            with self.assertRaises(PlayerError):
                self.player.launch()
            launch.assert_not_called()
        self.assertEqual(self.player.address.read()["pipe"], "isolated")

    def test_busy_pipe_is_not_treated_as_missing(self):
        self.player.address.write("isolated", 12)
        with patch("player.MpvIpc", return_value=self.ipc), \
                patch.object(self.ipc, "connect", side_effect=PipeBusyError("busy")), \
                patch("player.subprocess.Popen") as launch:
            with self.assertRaises(PipeBusyError):
                self.player.launch()
            launch.assert_not_called()
        self.assertEqual(self.player.address.read()["pipe"], "isolated")

    def test_close_while_player_lock_busy(self):
        started = threading.Event()
        release = threading.Event()

        def delayed():
            with self.player._lock:
                started.set()
                release.wait(2)

        self.player._ipc = self.ipc
        worker = threading.Thread(target=delayed)
        worker.start()
        try:
            self.assertTrue(started.wait(1))
            self.player.shutdown()
            self.assertTrue(worker.is_alive())
        finally:
            release.set()
            worker.join(timeout=3)
        self.assertTrue(self.ipc.closed.wait(1))
        self.ipc._file.write.assert_not_called()

    def test_outro_advance_rechecks_source_and_position_before_replacing_file(self):
        self.player._ipc = self.ipc
        self.ipc.command = Mock()
        for path, position in (("other.mkv", 98), ("current.mkv", 50)):
            self.player._query_state = Mock(return_value=dict(path=path, idle=False, position=position, outro_end=97))
            with patch("player.os.path.isfile", return_value=True), self.assertRaises(PlayerError):
                self.player.play("next.mkv", after_outro="current.mkv")
        self.ipc.command.assert_not_called()

    def test_play_without_known_duration(self):
        self.player._ipc = self.ipc
        state = dict(default_state(), path="clip.mkv", idle=False, running=True, duration=0)
        self.ipc.command = Mock()
        self.ipc.get_property = lambda key: {"file-format": "test", "seekable": False}.get(key)
        self.player._refresh_now = Mock(return_value=state)
        with patch("player.os.path.isfile", return_value=True):
            self.assertIs(self.player.play("clip.mkv", 45), state)
        self.assertEqual(self.ipc.command.call_count, 2)
        self.ipc.command.assert_called_with(["set_property", "pause", False], timeout=3.0)

    def test_unseekable_known_duration_and_paused_load(self):
        self.player._ipc = self.ipc
        self.ipc.command = Mock()
        self.ipc.get_property = Mock(return_value=False)
        self.player._refresh_now = Mock(return_value=dict(path="clip.mkv", idle=False, duration=100))
        with patch("player.os.path.isfile", return_value=True):
            self.player.play("clip.mkv", 45, autoplay=False)
        self.assertEqual(self.ipc.command.call_count, 2)
        self.ipc.command.assert_called_with(["set_property", "pause", True], timeout=3.0)

    def test_resume_cancelled_if_path_changed_during_seekability_check(self):
        self.player._ipc = self.ipc
        self.ipc.command = Mock()
        self.ipc.get_property = lambda key: {"seekable": True, "path": "other.mkv"}[key]
        self.player._refresh_now = Mock(return_value=dict(path="clip.mkv", idle=False, duration=100))
        with patch("player.os.path.isfile", return_value=True), self.assertRaises(PlayerError):
            self.player.play("clip.mkv", 45)
        self.ipc.command.assert_called_once_with(["loadfile", "clip.mkv", "replace"], timeout=8.0)

    def test_script_options_preserved(self):
        self.player.extra_args = ["--script-opts=a=1", "--script-opts", "b=2", "--quiet"]
        args = self.player._build_args("mpv", "isolated")
        self.assertIn("--script-opts=resume_last-autoload=no,a=1,b=2", args)
        self.assertIn("--quiet", args)

    def test_selecting_subtitle_reveals_hidden_track(self):
        self.ipc.command = Mock()
        self.player.commands.dispatch(self.ipc, "subtitle", {"id": 3})
        self.assertEqual([call.args[0] for call in self.ipc.command.call_args_list],
                         [["set_property", "sid", 3], ["set_property", "sub-visibility", True]])

    def test_dispatch(self):
        self.ipc.command = Mock()
        for action, params, expected in [
            ("subtitle", {"id": "no"}, ["set_property", "sid", "no"]),
            ("audio", {"id": 2}, ["set_property", "aid", 2]),
            ("seek_by", {"delta": -10}, ["seek", "-10.000", "relative+exact"]),
            ("skip_accept", {}, ["script-message", "intro-skip-accept"]),
            ("skip_cancel", {}, ["script-message", "intro-skip-cancel"]),
            ("next_episode", {}, ["script-message", "next-episode"]),
            ("blur", {}, ["script-binding", "censor-blur-toggle"]),
            ("night", {}, ["script-binding", "comfort-night-mode"]),
            ("sleep", {}, ["script-binding", "comfort-sleep-timer"]),
        ]:
            self.player.commands.dispatch(self.ipc, action, params)
            self.ipc.command.assert_called_with(expected)


if __name__ == "__main__":
    unittest.main()
