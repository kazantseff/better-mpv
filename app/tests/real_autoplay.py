"""Opt-in real mpv smoke test with isolated, generated media."""
from real_mpv import ControlBridge, clips, logging, Path, QGuiApplication, sys, tempfile, time


def run(qt, root, exe):
    paths = clips(root, 12)
    app = ControlBridge(str(root), str(root), exe, [
        "--no-config", "--no-load-scripts", "--vo=null", "--ao=null", "--force-window=no",
        "--no-resume-playback", "--no-save-position-on-quit"
    ], logger=logging.getLogger("integration"))
    app.settings["library_roots"] = [str(root / "Series")]
    app.tmdb._token = lambda: ""
    app.enable_async_commands()
    app.enable_async_scans()
    errors = []
    app.toast.connect(lambda msg, kind: errors.append(msg) if kind == "error" else None)

    def wait(check, timeout=16):
        deadline = time.monotonic() + timeout
        while not check():
            qt.processEvents()
            time.sleep(.025)
            assert time.monotonic() < deadline, (app._player_raw, app._plan, errors)
        assert not errors, errors

    try:
        app.initialize()
        wait(lambda: not app.loading)
        key = app.libraryCard(0)["id"]
        app.playShow(key)
        wait(lambda: app._plan and not app._command_active)
        app.selectAudio(2)
        app.selectSubtitle("no")
        wait(lambda: app.journal.options.get("tracks/" + key, {}).get("audio", {}).get("id") == 2)
        wait(lambda: app._player_raw["position"] > 2)
        app.seek(10)
        wait(lambda: bool(app.countdown))
        app.countdownAction(False)
        wait(lambda: not app.countdown and not app._command_active)
        assert app._player_raw["idle"]
        print("Countdown cancelled", flush=True)
        app.playEpisode(paths[0], key, True)
        wait(lambda: app._plan and not app._command_active and app._player_raw["aid"] == 2)
        app.seek(10)
        wait(lambda: bool(app.countdown))
        wait(lambda: app._player_raw["path"] == paths[1] and app._player_raw["aid"] == 2)
        print("Autoplay switched files and restored audio", flush=True)
        app.setAutoplay(False)
        wait(lambda: not app._command_active)
        app.seek(10)
        wait(lambda: app._player_raw["idle"])
        assert not app.countdown
        assert len(app.history["rows"]) >= 2
        print("Autoplay disabled and history recorded", flush=True)
    finally:
        if app.player_manager.state()["connected"]:
            app.player_manager.quit()
        app.shutdown()


if __name__ == "__main__":
    qt = QGuiApplication(["autoplay"])
    with tempfile.TemporaryDirectory() as tmp:
        run(qt, Path(tmp), sys.argv[1])
