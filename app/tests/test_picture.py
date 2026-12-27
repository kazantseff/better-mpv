import logging
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from bridge import ControlBridge
from playback import default_state, read_snapshot
from playback.commands import FILE_ACTIONS, PlayerCommands
from playback.ipc import PlayerError
from playback.picture import SHADERS, current_shader


class PictureTests(unittest.TestCase):
    def setUp(self):
        self.ipc = Mock()
        self.commands = PlayerCommands({})

    def snapshot(self, **props):
        self.ipc.get_properties.return_value = props
        return read_snapshot(self.ipc, embedded=True, process_id=None, level_label="", night_label="")

    @patch("shader_assets.Shader.installed", return_value=True)
    def test_shader_switch_keeps_custom_shaders_and_only_changes_current_file(self, installed):
        self.assertIn("shader", FILE_ACTIONS)
        custom = ["other/Anime4K_Restore_CNN_L.glsl", "custom shader.glsl"]
        paths = custom.copy()
        for name in ("soft", "sharp", "artcnn", "off"):
            self.ipc.get_property.return_value = paths
            self.commands.dispatch(self.ipc, "shader", {"name": name})
            paths = custom + ([str(SHADERS[name])] if name != "off" else [])
            self.ipc.command.assert_called_with(["set_property", "file-local-options/glsl-shaders", paths])
            self.assertEqual(self.snapshot(**{"glsl-shaders": paths})["shader"], name)
        self.assertEqual(current_shader(None), "off")

    def test_invalid_or_missing_shader_and_unavailable_chain_are_non_destructive(self):
        self.ipc.get_property.return_value = []
        with self.assertRaises(PlayerError):
            self.commands.dispatch(self.ipc, "shader", {"name": "unknown.glsl"})
        with patch("shader_assets.Shader.installed", return_value=False):
            with self.assertRaisesRegex(PlayerError, "setup.bat"):
                self.commands.dispatch(self.ipc, "shader", {"name": "sharp"})
            self.commands.dispatch(self.ipc, "shader", {"name": "sharp", "restore": True})
        self.ipc.get_property.return_value = None
        with self.assertRaises(PlayerError):
            self.commands.dispatch(self.ipc, "shader", {"name": "off"})
        self.ipc.command.assert_not_called()

    def test_deband_uses_live_state_and_leaves_shaders_and_strength_alone(self):
        self.assertIn("deband", FILE_ACTIONS)
        for enabled in (False, True):
            self.ipc.get_property.return_value = enabled
            self.commands.dispatch(self.ipc, "deband", {})
            self.ipc.command.assert_called_once_with(["set_property", "file-local-options/deband", not enabled])
            self.ipc.command.reset_mock()
            self.assertEqual(self.snapshot(deband=enabled)["deband"], enabled)
        self.ipc.get_property.return_value = None
        with self.assertRaises(PlayerError):
            self.commands.dispatch(self.ipc, "deband", {})
        self.ipc.command.assert_not_called()

    def test_deband_restore_is_absolute_even_if_mpv_already_changed(self):
        for enabled in (True, False):
            self.ipc.get_property.return_value = enabled
            self.commands.dispatch(self.ipc, "deband", {"enabled": enabled, "restore": True})
            self.ipc.command.assert_not_called()

    def test_artcnn_requires_more_than_1_3_on_both_axes_without_bars(self):
        props = {"current-vo": "gpu-next", "width": 1280, "height": 720}
        for w, h, bar, expected in [(1280, 720, 0, False), (1920, 1080, 0, True),
                                    (1664, 1080, 0, False), (1920, 1080, 72, False)]:
            state = self.snapshot(**props, **{"osd-dimensions": dict(w=w, h=h, mt=bar, mb=bar)})
            self.assertEqual(state["artcnnScale"], expected)
            self.assertTrue(state["pictureSupported"])
        self.assertFalse(self.snapshot(**{"current-vo": "null", "width": 1280})["pictureSupported"])
        self.assertFalse(self.snapshot()["artcnnScale"])


class AnimePictureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.paths = []
        for name in ("Animation/First/S01E01", "Animation/First/S02E01", "Animation/Second/S01E01",
                     "Shows/First/S01E01", "Films/First"):
            path = self.root / (name + ".mkv")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
            self.paths.append(str(path))
        self.open()

    def open(self):
        app = self.app = ControlBridge(str(self.root), str(self.root), logger=logging.getLogger("test"))
        self.addCleanup(app.shutdown)
        kinds = {str(self.root / folder): kind for folder, kind in
                 (("Animation", "anime"), ("Shows", "series"), ("Films", "movie"))}
        app.settings.update(library_roots=list(kinds), library_kinds=kinds)
        app.tmdb.prefetch = lambda shows: False
        app.tmdb._token = lambda: ""
        app.components.scans.reload(True, True)
        app.settings["features"]["tracks"] = False
        self.raw = default_state()
        app.player_manager.state = lambda: self.raw.copy()
        app.player_manager.command = Mock(side_effect=self.command)

    def command(self, action, params, expected_path):
        self.assertEqual(expected_path, self.raw["path"])
        if action == "shader":
            self.raw["shader"] = params["name"]
        elif action == "deband":
            self.raw["deband"] = params.get("enabled", not self.raw["deband"])
        return self.raw.copy()

    def play(self, path, **changes):
        self.raw = dict(default_state(), running=True, connected=True, idle=False, path=path, pictureSupported=True)
        self.raw.update(changes)
        self.app.components.now_playing.sync()
        self.app.components.observer.observe()
        return self.raw["shader"], self.raw["deband"]

    def test_reopen_and_switch_between_anime_including_explicit_off(self):
        first, next_season, second, series, film = self.paths
        self.play(first)
        self.app.setShader("artcnn")
        self.app.toggleDeband()
        self.assertEqual(self.play(second), ("off", False))
        self.app.setShader("sharp")
        self.assertEqual(self.play(next_season), ("artcnn", True))
        self.app.setShader("off")
        self.app.toggleDeband()
        self.app.shutdown()
        self.open()
        self.assertEqual(self.play(first, shader="soft", deband=True), ("off", False))
        self.assertEqual(self.play(second, deband=True), ("sharp", True))
        for other in (series, film, "unlisted.mkv"):
            self.assertEqual(self.play(other), ("off", False))
            self.app.setShader("soft")
            self.app.toggleDeband()
        self.assertEqual(len([k for k in self.app.journal.options if k.startswith("picture/")]), 2)

    def test_wait_for_video_and_restore_once_without_saving_load_defaults(self):
        first, following = self.paths[:2]
        self.play(first)
        self.app.setShader("soft")
        self.app.toggleDeband()
        self.app.player_manager.command.reset_mock()
        self.play(following, pictureSupported=False)
        self.app.player_manager.command.assert_not_called()
        with patch.object(self.app.journal, "save") as save:
            self.assertEqual(self.play(following), ("soft", True))
            self.app.components.observer.observe()
            self.assertEqual(self.app.player_manager.command.call_count, 2)
            save.assert_not_called()
        self.assertEqual(self.play(following, pid=42), ("soft", True))

    def test_failed_or_stale_command_does_not_change_preferences(self):
        first, following, other = self.paths[:3]
        self.play(first)
        self.app.setShader("soft")
        with patch.object(self.app.player_manager, "command", side_effect=PlayerError("test")):
            self.app.setShader("sharp")
        with patch.object(self.app.player_manager, "command", return_value=dict(self.raw, path=other, deband=True)):
            self.app.toggleDeband()
        self.assertEqual(self.play(following), ("soft", False))
        self.assertEqual(self.play(other), ("off", False))
