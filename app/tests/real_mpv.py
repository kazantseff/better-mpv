"""Opt-in Windows integration test. Requires a local mpv.exe and ffmpeg on PATH."""
import argparse
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software")
if "WINDIR" in os.environ:
    os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtCore import QEvent, QUrl, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle

from bridge import ControlBridge
from player import PlayerError


def clips(root, seconds):
    folder = root / "Series" / "Тест playback"
    folder.mkdir(parents=True)
    paths = [folder / f"S01E{i:02}.mkv" for i in range(1, 5)]
    subtitle = root / "sample.srt"
    subtitle.write_text("1\n00:00:00,000 --> 00:00:20,000\nTest\n", encoding="utf-8")
    subprocess.run([
        "ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24",
        "-f", "lavfi", "-i", "sine=frequency=330", "-f", "lavfi", "-i", "sine=frequency=660",
        "-i", str(subtitle), "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:s",
        "-c:v", "libx264", "-threads", "2", "-preset", "ultrafast", "-crf", "32", "-g", "24",
        "-c:a", "aac", "-c:s", "srt", "-t", str(seconds), str(paths[0]),
    ], check=True, timeout=120)
    for path in paths[1:]:
        shutil.copyfile(paths[0], path)
    return list(map(str, paths))


def run(qt, exe, root, duration):
    paths = clips(root, int(duration / 4) + 90)
    history = root / "watch_progress.json"
    entries = {}

    def save(path, position):
        entries[path] = dict(path=path, position=position, duration=int(duration / 4) + 90, updated=time.time())
        history.write_text(json.dumps({"entries": entries}), encoding="utf-8")

    save(paths[0], 12)
    errors = []
    started = time.monotonic()
    process = None
    app = engine = window = None

    def pump(seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            qt.processEvents()
            time.sleep(0.01)
        qt.processEvents()
        assert not errors, errors[:3]

    def wait(condition, label, timeout=12):
        deadline = time.monotonic() + timeout
        while not condition():
            assert time.monotonic() < deadline, (label, app.player, errors)
            pump(0.025)
        pump(0.02)

    def open_center():
        nonlocal app, engine, window
        app = ControlBridge(str(root), str(root), str(exe), [
            "--no-config", "--no-load-scripts", "--vo=null", "--ao=null", "--force-window=no",
            "--no-resume-playback", "--no-save-position-on-quit",
        ], logger=logging.getLogger("integration"))
        app.settings["library_roots"] = [str(root / "Series")]
        app.tmdb._token = lambda: ""
        app.enable_async_commands()
        app.enable_async_scans()
        app.toast.connect(lambda msg, kind: errors.append(msg) if kind == "error" else None)
        app.initialize()
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("app", app)
        engine.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "qml" / "Main.qml")))
        window = engine.rootObjects()[0]
        wait(lambda: not app.loading, "library")
        assert app.librarySize == 1 and app.libraryCard(0)["episodeCount"] == len(paths)
        app.navigate("player")

    def close_center():
        if window:
            window.close()
        app.shutdown()
        if engine:
            engine.deleteLater()
            qt.sendPostedEvents(None, QEvent.DeferredDelete)

    def command(fn, condition):
        fn()
        wait(lambda: not app.components.commands.active and condition(app.player), str(fn))

    old_handler = qInstallMessageHandler(lambda level, context, message: errors.append(message))
    try:
        open_center()
        app.launchPlayer()
        wait(lambda: not app.playerBusy and app.player["connected"], "launch", 18)
        process = app.player_manager._process
        assert app.player["idle"] and process.pid == app.player["pid"]
        print(app.player_manager._ipc.get_property("mpv-version"), "idle PID", process.pid, flush=True)
        show_id = app.libraryCard(0)["id"]
        samples = 0
        for index, path in enumerate(paths):
            if index == 0:
                app.playShow(show_id)
            else:
                app.playEpisode(path, show_id, True)
            wait(lambda: not app.playerBusy and app.player["path"] == path and app.player["position"] > 0, "play")
            panel = app.player
            assert panel["pid"] == process.pid and panel["current"]["inLibrary"]
            assert abs(panel["position"] - (app.components.preferences.resume_start(12) if index == 0 else 0)) < 2, panel
            assert len(panel["audioTracks"]) == 2 and len(panel["subTracks"]) == 1
            assert app.player_manager._ipc.get_property("video-codec")
            if index:
                try:
                    app.player_manager.command("seek", {"position": 60}, expected_path=paths[index-1])
                except PlayerError as exc:
                    assert "сменился" in str(exc)
                else:
                    raise AssertionError("obsolete command accepted")
            command(app.togglePause, lambda p: p["paused"])
            command(lambda: app.seek(17), lambda p: abs(p["position"] - 17) < 0.15)
            command(lambda: app.seekBy(-5), lambda p: abs(p["position"] - 12) < 0.15)
            command(lambda: app.selectAudio(2), lambda p: p["aid"] == 2)
            command(lambda: app.selectSubtitle("1"), lambda p: p["subsAnySelected"])
            if index == 0:
                ipc = app.player_manager._ipc
                baseline = ipc.get_property("sub-font-size")
                command(lambda: app.saveSubtitles("Arial", 49, "#FFEEDD", 3, 83), lambda p: True)
                assert ipc.get_property("sub-font-size") == 49, errors
                assert ipc.get_property("sub-font") == "Arial"
                assert ipc.get_property("sub-pos") == 83
                assert ipc.get_property("sub-outline-size") == 3
                assert ipc.get_property("sub-color").upper().endswith("FFEEDD")
                command(lambda: app.subtitleDelay(.45), lambda p: abs(p["delay"] - .45) < .001)
                command(lambda: app.saveSubtitles("", 0, "", 0, 0), lambda p: True)
                assert ipc.get_property("sub-font-size") == baseline, errors
                ipc.command(["af", "add", "@other:lavfi=[volume=0.95]"])
                for enabled in (True, False, True, False):
                    command(lambda: app.normalizeAudio(enabled), lambda p: p["levelsOn"] == enabled)
                    assert any(f.get("label") == "other" for f in ipc.get_property("af"))
                command(lambda: app.saveSubtitles("Arial", 46, "#FFFFFF", 2, 91), lambda p: True)
                command(lambda: app.normalizeAudio(True), lambda p: p["levelsOn"])
                print("Subtitle styling, delay, reset and audio filter toggling passed", flush=True)
            else:
                assert not app.player["delay"]
                wait(lambda: app.player["levelsOn"] and app.player_manager._ipc.get_property("sub-font-size") == 46,
                     "restore audio and subtitle profile")
                if index == 3:
                    command(lambda: app.setFeature("levels", False), lambda p: not p["levelsOn"])
                    command(lambda: app.setFeature("custom", False), lambda p: True)
                    assert app.player_manager._ipc.get_property("sub-font-size") == baseline
            command(app.toggleSubtitles, lambda p: not p["subVisibility"])
            command(app.toggleSubtitles, lambda p: p["subVisibility"])
            command(lambda: app.selectSubtitle("no"), lambda p: not p["subsAnySelected"])
            command(lambda: app.setVolume(35 + index), lambda p: p["volumeInt"] == 35 + index)
            command(app.toggleMute, lambda p: p["mute"])
            command(app.toggleMute, lambda p: not p["mute"])
            command(app.togglePause, lambda p: not p["paused"] and p["position"] > 12.2)
            app.rescan()
            wait(lambda: not app.rescanBusy, "rescan")
            print(f"{time.monotonic()-started:.1f}s episode {index+1} controls and rescan passed", flush=True)
            if index == 2:
                before = app.player["position"]
                close_center()
                pump(1.1)
                assert process.poll() is None
                open_center()
                wait(lambda: app.player["connected"] and app.player["position"] > before + 0.5, "reconnect")
                assert app.player["pid"] == process.pid and app.player["path"] == path
                print("Detached and reconnected, same PID, playback advanced", flush=True)
            last = app.player["position"]
            deadline = time.monotonic() + duration / len(paths)
            while True:
                pump(2)
                state = app.player
                assert state["connected"] and state["pid"] == process.pid and state["path"] == path
                assert state["position"] > last, (last, state)
                last = state["position"]
                final_sample = time.monotonic() >= deadline
                if final_sample:
                    # Let the live journal flush a newer position before testing
                    # that an external save takes precedence by timestamp.
                    wait(lambda: app.player["position"] > last, "advance before pause")
                    command(app.togglePause, lambda player: player["paused"])
                save(path, last)
                samples += 1
                if samples % 30 == 0:
                    print(f"{time.monotonic()-started:.1f}s {samples} playback samples passed", flush=True)
                if final_sample:
                    break
            wait(lambda: app.latestCard["progress"]["activePath"] == path
                 and app.latestCard["progress"]["position"] == last, "history refresh")
            command(app.togglePause, lambda player: not player["paused"])
        app.quitMpv()
        wait(lambda: not app.playerBusy and not app.player["running"], "quit")
        assert process.wait(timeout=5) == 0 and not app.player_manager.address.path.exists()
        print(f"PASS {samples} samples, 3 switches, normal exit, {time.monotonic()-started:.1f}s", flush=True)
    finally:
        try:
            if app:
                process = process or app.player_manager._process
                close_center()
            if process and process.poll() is None:
                process.terminate()
                process.wait(timeout=5)
        finally:
            qInstallMessageHandler(old_handler)
    assert not errors, errors[:3]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mpv", type=Path)
    parser.add_argument("--seconds", type=int, default=8)
    args = parser.parse_args()
    if not args.mpv.is_file() or args.seconds < 8:
        parser.error("Pass the installed mpv.exe path and at least 8 seconds.")
    QQuickStyle.setStyle("Basic")
    qt = QGuiApplication(["real-mpv-test"])
    qt.setQuitOnLastWindowClosed(False)
    with tempfile.TemporaryDirectory() as tmp:
        run(qt, args.mpv.resolve(), Path(tmp), args.seconds)
