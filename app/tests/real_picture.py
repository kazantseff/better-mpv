"""Opt-in Windows render test. Run with mpv.exe as the argument and ffmpeg on PATH."""
import ctypes
from ctypes import wintypes
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playback import read_snapshot
from playback.commands import PlayerCommands
from playback.ipc import MpvIpc


def clip(root, height):
    dest = root / f"test-{height}.mkv"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"testsrc2=size={height*8//9*2}x{height}:rate=24", "-t", "4" if height != 720 else "40", "-c:v", "libx264",
                    "-threads", "2", "-preset", "ultrafast", str(dest)], check=True, timeout=30)
    return str(dest)


def run(exe, root, hwnd):
    hd, low, sd = clip(root, 1080), clip(root, 720), clip(root, 480)
    log = root / "render.log"
    pipe = r"\\.\pipe\picture-" + uuid.uuid4().hex
    ipc = MpvIpc(pipe)
    commands = PlayerCommands({})
    proc = subprocess.Popen([exe, "--no-config", "--no-load-scripts", "--no-audio", "--idle=yes",
                             "--pause", "--no-osc", "--no-resume-playback", "--no-save-position-on-quit",
                             f"--wid={hwnd}", f"--input-ipc-server={pipe}", f"--log-file={log}",
                             f"--gpu-shader-cache-dir={root}", hd], cwd=root,
                            creationflags=subprocess.CREATE_NO_WINDOW)

    def snapshot():
        return read_snapshot(ipc, embedded=True, process_id=proc.pid, level_label="", night_label="")

    def wait_for(predicate):
        deadline = time.monotonic() + 15
        while not predicate():
            assert time.monotonic() < deadline, "render timeout"
            time.sleep(.05)

    def passes():
        return " ".join(p["desc"] for p in (ipc.get_property("vo-passes", timeout=15) or {}).get("fresh", []))

    def switch(name, expected):
        start = time.monotonic()
        commands.dispatch(ipc, "shader", {"name": name})
        time.sleep(.04)
        wait_for(lambda: snapshot()["shader"] == name)
        wait_for(lambda: {tag for tag in ("Anime4K", "ArtCNN") if tag in passes()} == expected)
        print(name, round(time.monotonic() - start, 3), "s", flush=True)

    try:
        ipc.connect(6)
        wait_for(lambda: ipc.get_property("width") == 1920 and passes())
        assert snapshot()["pictureSupported"] and not snapshot()["artcnnScale"]
        commands.dispatch(ipc, "deband", {})
        wait_for(lambda: "deband" in passes().lower())
        for _ in range(2):
            switch("soft", {"Anime4K"})
            wait_for(lambda: "Soft" in passes())
            switch("sharp", {"Anime4K"})
            wait_for(lambda: "Soft" not in passes())
            switch("off", set())
            assert snapshot()["deband"] and "deband" in passes().lower()
        switch("artcnn", set())
        ipc.command(["loadfile", low, "replace"])
        wait_for(lambda: ipc.get_property("width") == 1280 and snapshot()["artcnnScale"])
        assert snapshot()["shader"] == "off" and not snapshot()["deband"]
        switch("artcnn", {"ArtCNN"})
        wait_for(lambda: "Depth-To-Space" in passes())
        commands.dispatch(ipc, "deband", {})
        wait_for(lambda: "deband" in passes().lower() and "Depth-To-Space" in passes())
        ipc.command(["seek", "0", "absolute+exact"])
        ipc.command(["set_property", "pause", False])
        time.sleep(1)
        started = ipc.get_property("time-pos")
        drops = ipc.get_property("frame-drop-count")
        time.sleep(30)
        assert "Depth-To-Space" in passes()
        elapsed = ipc.get_property("time-pos") - started
        assert elapsed > 28, elapsed
        print("played", round(elapsed, 2), "s, dropped frames", ipc.get_property("frame-drop-count") - drops)
        commands.dispatch(ipc, "deband", {})
        wait_for(lambda: "deband" not in passes().lower() and "Depth-To-Space" in passes())
        switch("off", set())
        switch("artcnn", {"ArtCNN"})
        ipc.command(['loadfile', sd, 'replace'])
        wait_for(lambda: ipc.get_property('height') == 480 and snapshot()['artcnnScale'])
        assert snapshot()['shader'] == 'off'
        switch('artcnn', {'ArtCNN'})
        wait_for(lambda: 'Depth-To-Space' in passes())
    finally:
        try:
            if not ipc.closed.is_set():
                ipc.command(["quit"])
            proc.wait(5)
        finally:
            ipc.close()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    errors = [line for line in log.read_text(errors="replace").splitlines() if "[e][" in line or "[f][" in line]
    assert not errors, errors[:3]


if __name__ == "__main__":
    user = ctypes.windll.user32
    user.CreateWindowExW.restype = wintypes.HWND
    # Hidden native parent with a fixed render area, independent of desktop resolution.
    handle = user.CreateWindowExW(0, "STATIC", "", 0x80000000, 0, 0, 1920, 1080, None, None, None, None)
    assert handle
    try:
        with tempfile.TemporaryDirectory() as tmp:
            run(str(Path(sys.argv[1]).resolve()), Path(tmp), handle)
    finally:
        user.DestroyWindow(wintypes.HWND(handle))
