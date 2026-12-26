"""Reproducible offline benchmark. Run with the target gui directory as the cwd."""
import json
import logging
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time

os.environ.update(QT_QPA_PLATFORM="offscreen", QT_QUICK_BACKEND="software", QT_SCALE_FACTOR="1")
if "WINDIR" in os.environ:
    os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ["WINDIR"]) / "Fonts"))

from PySide6.QtCore import QEvent, QUrl, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication, QFont
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest

sys.path.insert(0, str(Path.cwd()))
from bridge import ControlBridge


def pump():
    for _ in range(3):
        QGuiApplication.processEvents()


def sample(label, operation, repeats=9):
    results = []
    for _ in range(repeats):
        start = time.perf_counter()
        operation()
        pump()
        results.append(1000 * (time.perf_counter() - start))
    print(f"{label:30s} {statistics.median(results):8.2f} ms  n={repeats}")


def make_bridge(tmp):
    app = ControlBridge(tmp, tmp, logger=logging.getLogger("offline"))
    app.settings["library_roots"] = []
    app.tmdb._token = lambda: ""
    app.tmdb.prefetch = lambda shows: False
    app.player_manager.try_reconnect = lambda: False
    return app


def disk_test(tmp):
    app = make_bridge(tmp)
    root = Path(tmp) / "Series"
    app.settings["library_roots"] = [str(root)]
    for n in range(75):
        for season in range(1, 4):
            folder = root / f"Test {n}" / f"Season {season}"
            folder.mkdir(parents=True)
            for episode in range(1, 21):
                (folder / f"Test S{season:02}E{episode:02}.mkv").touch()
    app.components.scans.reload(True, True)

    def automatic():
        app.library._raw_time = 0
        app.components.scans.reload()
        assert app.components.catalog.snapshot["episode_count"] == 4500

    sample("Expired scan, 4500 files", automatic, 5)
    sample("Forced scan, 4500 files", lambda: app.components.scans.reload(True), 5)
    app.shutdown()


def ui_test(tmp):
    app = make_bridge(tmp)
    shows, entries = [], {}
    for i in range(150):
        count = 500 if i == 0 else 24
        episodes = [
            dict(path=f"group{i}/{j}.mkv", id=f"{i}-{j}", filename=f"{j}.mkv",
                 label=f"S01E{j:02}", season=1, episode=j)
            for j in range(1, count + 1)
        ]
        season = dict(season=1, episode_count=count, started_count=0, completed_episode_count=0)
        shows.append(dict(id=str(i), folder=f"Test {i:04}", kind="anime" if i % 2 else "series",
                          show_dir=str(i), root="", episode_count=count, seasons=[season], episodes=episodes))
        if i < 50:
            entries[str(i)] = dict(path=episodes[0]["path"], duration=1200, position=230, updated=900-i)
    app.library._raw_scan = lambda force=False: dict(shows=shows, roots=[], episode_count=4076)
    history = Path(app.settings["resume_state_file"])

    def progress():
        entries["0"]["position"] += 12
        history.write_text(json.dumps({"entries": entries}), encoding="utf-8")
        app.components.scans.reload()

    def search():
        app.setSearch("001")
        pump()
        app.clearSearch()

    progress()
    app.components.scans.reload(True, True)
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("app", app)
    engine.load(QUrl.fromLocalFile(str(Path.cwd() / "qml" / "Main.qml")))
    window = engine.rootObjects()[0]
    assert isinstance(window, QQuickWindow)
    QTest.qWait(260)
    sample("Home progress", progress)
    app.navigate("library")
    QTest.qWait(260)
    sample("Library progress", progress)
    sample("Search + clear", search)
    assert app.librarySize == 150
    app.openShow("0")
    QTest.qWait(260)
    sample("500 episode progress", progress)
    assert app.selectedShow["progress"]["position"] == entries["0"]["position"]
    raw = app.player_manager.state()
    raw.update(running=True, connected=True, idle=False, path=entries["0"]["path"],
               duration=1200, position=120, volume=55,
               tracks=[dict(id=i, type="sub" if i > 5 else "audio", title=str(i)) for i in range(1, 17)])
    app.player_manager.state = lambda: raw.copy()
    app.navigate("player")
    QTest.qWait(260)

    def playback():
        for _ in range(40):
            raw["position"] += 0.25
            app.components.now_playing.sync()
            pump()
        assert app.player["position"] == raw["position"]

    sample("40 playback updates", playback)
    window.close()
    engine.deleteLater()
    QGuiApplication.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == "__main__":
    QQuickStyle.setStyle("Basic")
    qt = QGuiApplication(["benchmark"])
    qt.setFont(QFont("Segoe UI", 10))
    errors = []
    qInstallMessageHandler(lambda level, context, message: errors.append(message))
    with tempfile.TemporaryDirectory() as tmp:
        ui_test(tmp)
    if "--disk" in sys.argv:
        with tempfile.TemporaryDirectory() as tmp:
            disk_test(tmp)
    assert not errors, errors[:4]
