"""Two overlapping offline launches with a dedicated QLocalServer name."""
import os
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

START_TIMEOUT = 30


def child(folder, name, number):
    os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
    if "WINDIR" in os.environ:
        os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    if sys.platform == "win32":
        os.environ.pop("QT_D3D_NO_FLIP", None)
    import main
    if sys.platform == "win32":
        assert os.environ.get("QT_D3D_NO_FLIP") == "1"
    main.SERVER_NAME = name
    original = main.ControlBridge.initialize
    connect_activation = main._connect_activation

    def initialize(bridge):
        bridge.settings["library_roots"] = []
        bridge.player_manager.try_reconnect = lambda: False
        bridge.tmdb._token = lambda: ""
        (folder / f"started-{number}").touch()
        assert number == "1", "second launch started a second bridge"
        original(bridge)

    def observe_activation(server, window, bridge):
        # Keep the owner alive until the other process actually contacts it.
        def contacted():
            (folder / "activated").touch()
            main.QTimer.singleShot(0, main.QGuiApplication.quit)

        connect_activation(server, window, bridge)
        server.newConnection.connect(contacted)
        if server.hasPendingConnections():
            contacted()

    main.ControlBridge.initialize = initialize
    main._connect_activation = observe_activation
    return main.main(["--config-dir", str(folder), "--state-dir", str(folder)])


def wait_for_start(first, marker):
    deadline = time.monotonic() + START_TIMEOUT
    while not marker.exists():
        code = first.poll()
        if code is not None:
            raise AssertionError(f"first launch exited before initialization (code {code})")
        if time.monotonic() >= deadline:
            raise TimeoutError(f"first launch did not reach initialization in {START_TIMEOUT}s")
        time.sleep(0.02)


def run():
    name = "better-mpv-start-test-" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory() as tmp:
        @contextmanager
        def launch(i):
            with subprocess.Popen([sys.executable, "-B", __file__, tmp, name, str(i)]) as proc:
                try:
                    yield proc
                finally:
                    if proc.poll() is None:
                        proc.kill()

        with launch(1) as first:
            wait_for_start(first, Path(tmp) / "started-1")
            with launch(2) as second:
                assert second.wait(START_TIMEOUT) == 0, "activation process failed"
                assert first.wait(START_TIMEOUT) == 0, "first launch failed"
        assert (Path(tmp) / "activated").exists(), "no activation reached the first window"
        assert not (Path(tmp) / "started-2").exists(), "second launch started a second bridge"
        log = (Path(tmp) / "control_center" / "native.log").read_text("utf-8")
        assert "QML window created: 1400x900" in log
        print("PASS two overlapping starts, one control center")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        raise SystemExit(child(Path(sys.argv[1]), *sys.argv[2:]))
    run()
