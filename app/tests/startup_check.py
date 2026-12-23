"""Two overlapping offline launches with a dedicated QLocalServer name."""
import os
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path


def child(folder, name, number):
    os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
    if "WINDIR" in os.environ:
        os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))
    sys.path.insert(0, str(Path.cwd()))
    import main
    main.SERVER_NAME = name
    original = main.ControlBridge.initialize

    def initialize(bridge):
        bridge.settings["library_roots"] = []
        bridge.player_manager.try_reconnect = lambda: False
        bridge.tmdb._token = lambda: ""
        (folder / f"started-{number}").touch()
        # Widen the race between the first launch and the arrival of another F9.
        time.sleep(0.7)
        original(bridge)
        main.QTimer.singleShot(1300, main.QGuiApplication.quit)

    main.ControlBridge.initialize = initialize
    return main.main(["--config-dir", str(folder), "--state-dir", str(folder)])


def run():
    name = "better-mpv-start-test-" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory() as tmp:
        def launch(i):
            return subprocess.Popen([sys.executable, "-B", __file__, tmp, name, str(i)])

        with launch(1) as first:
            deadline = time.monotonic() + 6
            while not (Path(tmp) / "started-1").exists():
                assert time.monotonic() < deadline and first.poll() is None
                time.sleep(0.01)
            with launch(2) as second:
                assert second.wait(10) == 0
                assert first.wait(10) == 0
        assert not (Path(tmp) / "started-2").exists(), "second launch started a second bridge"
        log = (Path(tmp) / "control_center" / "native.log").read_text("utf-8")
        assert "QML window created: 1400x900" in log
        print("PASS two overlapping starts, one control center")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        raise SystemExit(child(Path(sys.argv[1]), *sys.argv[2:]))
    run()
