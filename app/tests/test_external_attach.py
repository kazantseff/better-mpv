"""Подключение центра к уже запущенному вручную mpv (общий IPC-канал)."""
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from player import PipeBusyError, PlayerError, PlayerManager, default_state


class FakeIpc:
    def __init__(self, pipe):
        self.pipe_path = pipe
        self.closed = threading.Event()
        self.last_error = None
        self.connected = False
        self.close_calls = 0

    def connect(self, timeout=1.0):
        self.connected = True

    def close(self):
        self.close_calls += 1
        self.closed.set()


class ExternalAttachTests(unittest.TestCase):
    EXTERNAL = r"\\.\pipe\better-mpv-gui-test"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.player = PlayerManager(
            {"control_dir": tmp.name, "comfort": {"night_filter_label": "test"}},
            external_pipe=self.EXTERNAL,
        )
        self.addCleanup(self.player.shutdown)

    def _factory(self, ipcs, *, connections=None):
        def factory(pipe, name="mpv"):
            ipc = ipcs.get(pipe)
            if ipc is None:
                ipc = FakeIpc(pipe)
                error = (connections or {}).get(pipe)
                if error is not None:
                    def fail(timeout=0.8):
                        raise error
                    ipc.connect = fail
                ipcs[pipe] = ipc
            return ipc
        return factory

    def test_attaches_to_external_pipe_when_no_saved_address(self):
        ipcs = {}
        state = dict(default_state(), running=True, connected=True, idle=False, path="clip.mkv", pid=77)
        with patch("player.MpvIpc", side_effect=self._factory(ipcs)), \
                patch.object(self.player, "_query_state", return_value=state):
            self.assertTrue(self.player.try_reconnect())
            self.assertEqual(self.player.state()["pid"], 77)
            self.assertEqual(self.player.state()["path"], "clip.mkv")
            self.assertEqual(self.player._read_player_json()["pipe"], self.EXTERNAL)
            self.assertEqual(list(ipcs), [self.EXTERNAL])

    def test_saved_pipe_has_priority(self):
        self.player._write_player_json("saved-pipe", 12)
        tried = []

        def factory(pipe, name="mpv"):
            tried.append(pipe)
            return FakeIpc(pipe)

        state = dict(default_state(), running=True, connected=True, pid=12)
        with patch("player.MpvIpc", side_effect=factory), \
                patch.object(self.player, "_query_state", return_value=state):
            self.assertTrue(self.player.try_reconnect())
            self.assertEqual(tried, ["saved-pipe"])
        self.assertEqual(self.player._read_player_json()["pipe"], "saved-pipe")

    def test_falls_back_to_external_when_saved_pipe_is_gone(self):
        self.player._write_player_json("saved-pipe", 12)
        ipcs = {}
        state = dict(default_state(), running=True, connected=True, pid=88)
        with patch("player.MpvIpc", side_effect=self._factory(ipcs, connections={"saved-pipe": PlayerError("gone")})), \
                patch.object(self.player, "_query_state", return_value=state):
            self.assertTrue(self.player.try_reconnect())
        self.assertEqual(self.player.state()["pid"], 88)
        self.assertEqual(self.player._read_player_json()["pipe"], self.EXTERNAL)

    def test_external_pipe_busy_is_not_an_error_for_probe(self):
        ipcs = {}
        with patch("player.MpvIpc", side_effect=self._factory(ipcs, connections={self.EXTERNAL: PipeBusyError("busy")})), \
                patch.object(self.player, "_query_state") as query:
            self.assertFalse(self.player.try_reconnect())
            query.assert_not_called()
        self.assertIsNone(self.player._ipc)

    def test_clear_osd_sends_show_text_empty(self):
        ipc = Mock()
        ipc.closed.is_set.return_value = False
        self.player._ipc = ipc
        self.assertTrue(self.player.clear_osd())
        ipc.command.assert_called_once_with(["show-text", "", "0"], timeout=1.0)
        self.player._ipc = None

    def test_launch_attaches_to_external_mpv_instead_of_spawning_second(self):
        ipcs = {}
        state = dict(default_state(), running=True, connected=True, pid=99)
        with patch("player.MpvIpc", side_effect=self._factory(ipcs)), \
                patch.object(self.player, "_query_state", return_value=state), \
                patch("player.subprocess.Popen") as popen:
            self.player.launch()
            popen.assert_not_called()
        self.assertEqual(self.player.state()["pid"], 99)
        self.assertEqual(self.player._read_player_json()["pipe"], self.EXTERNAL)


if __name__ == "__main__":
    unittest.main()
