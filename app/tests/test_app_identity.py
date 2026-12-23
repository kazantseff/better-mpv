"""Application identity: corrected name, Windows AppUserModelID and icon assets."""
import os
import struct
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

HERE = Path(__file__).resolve().parent
GUI = HERE.parent
if str(GUI) not in sys.path:
    sys.path.insert(0, str(GUI))

from PySide6.QtGui import QGuiApplication, QImage

import main as main_mod


class AppIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QGuiApplication.instance() or QGuiApplication(["identity-test"])

    def test_display_name_matches_qml_and_installer(self):
        self.assertEqual(main_mod.APP_NAME, "BetterMPV")
        self.assertEqual(main_mod.APP_DISPLAY_NAME, "BetterMPV — Центр управления")
        self.assertEqual(main_mod.APP_USER_MODEL_ID, "BetterMPV.Center")
        qml = (GUI / "qml" / "Main.qml").read_text(encoding="utf-8")
        self.assertIn(f"title: T.t('{main_mod.APP_DISPLAY_NAME}')", qml)
        installer = GUI.parent / "tools" / "install.ps1"
        text = installer.read_text(encoding="utf-8-sig")
        self.assertIn(main_mod.APP_DISPLAY_NAME, text)
        self.assertIn(main_mod.APP_USER_MODEL_ID, text)
        self.assertIn("BetterMpvShortcutIdentity", text)

    @unittest.skipUnless(os.name == "nt", "Windows installer")
    def test_install_preserves_configuration_and_reinstalls(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "sample profile"
            options = profile / "script-opts"
            options.mkdir(parents=True)
            custom = "enabled=no\nflush_interval=9\n"
            (options / "watch_time.conf").write_text(custom)
            (options / "open_gui.conf").write_text("key=F5\nmain_script=old\n")
            (profile / "mpv.conf").write_text("volume=65")
            (profile / "scripts").mkdir()
            (profile / "scripts" / "open_gui.lua").write_text("previous script")
            for _ in range(2):
                subprocess.run([
                    "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                    str(GUI.parent / "tools" / "install.ps1"), "-ConfigDir", str(profile), "-SkipShortcut",
                ], stdout=subprocess.DEVNULL, check=True, timeout=30)
            self.assertEqual((options / "watch_time.conf").read_text(), custom)
            self.assertEqual((profile / "mpv.conf").read_text(), "volume=65")
            launcher = (options / "open_gui.conf").read_text(encoding="utf-8")
            self.assertIn("key=F5", launcher)
            self.assertEqual(launcher.count("main_script="), 1)
            self.assertIn(str(GUI / "main.py"), launcher)
            old = list((profile / "better-mpv-backups").glob("*/open_gui.lua"))
            self.assertEqual([x.read_text() for x in old], ["previous script"])
            self.assertTrue((profile / "scripts" / "watch_time.lua").is_file())

    def test_icon_is_multisize_and_loaded(self):
        ico = GUI / "assets" / "better-mpv.ico"
        data = ico.read_bytes()
        reserved, kind, count = struct.unpack_from("<HHH", data, 0)
        self.assertEqual((reserved, kind, count), (0, 1, 7))
        sizes = []
        for index in range(count):
            width, height, _, _, planes, bpp, length, offset = struct.unpack_from(
                "<BBBBHHII", data, 6 + 16 * index,
            )
            sizes.append((256 if width == 0 else width, 256 if height == 0 else height))
            self.assertEqual((planes, bpp), (1, 32))
            self.assertGreater(length, 0)
            self.assertLessEqual(offset + length, len(data))
        self.assertEqual(
            sizes,
            [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
        )
        icon = main_mod.load_window_icon()
        self.assertFalse(icon.isNull())
        loaded = {(size.width(), size.height()) for size in icon.availableSizes()}
        self.assertTrue({(16, 16), (32, 32), (48, 48), (256, 256)} <= loaded)
        image = QImage(str(GUI / "assets" / "better-mpv-256.png"))
        self.assertEqual((image.width(), image.height()), (256, 256))
        self.assertTrue(image.hasAlphaChannel())
        self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
        self.assertGreater(image.pixelColor(128, 128).alpha(), 0)


if __name__ == "__main__":
    unittest.main()
