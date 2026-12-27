import unittest
from unittest.mock import Mock, patch

from playback import read_snapshot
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

    def test_shader_switch_keeps_custom_shaders_and_only_changes_current_file(self):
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
        with patch("pathlib.Path.is_file", return_value=False), self.assertRaises(PlayerError):
            self.commands.dispatch(self.ipc, "shader", {"name": "sharp"})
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

    def test_artcnn_requires_more_than_1_3_on_both_axes_without_bars(self):
        props = {"current-vo": "gpu-next", "width": 1280, "height": 720}
        for w, h, bar, expected in [(1280, 720, 0, False), (1920, 1080, 0, True),
                                    (1664, 1080, 0, False), (1920, 1080, 72, False)]:
            state = self.snapshot(**props, **{"osd-dimensions": dict(w=w, h=h, mt=bar, mb=bar)})
            self.assertEqual(state["artcnnScale"], expected)
            self.assertTrue(state["pictureSupported"])
        self.assertFalse(self.snapshot(**{"current-vo": "null", "width": 1280})["pictureSupported"])
        self.assertFalse(self.snapshot()["artcnnScale"])
