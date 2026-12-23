"""Exercise the manager on a real Windows pipe with a local mpv stand-in."""
import json
import os
import sys
import tempfile
import threading
import uuid
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtNetwork import QLocalServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from player import PlayerError, PlayerManager


def main():
    if os.name != "nt":
        raise SystemExit("Windows named pipes required")
    app = QCoreApplication([])
    server = QLocalServer()
    name = "better-mpv-control-test-" + uuid.uuid4().hex
    assert server.listen(name), server.errorString()
    values = {"pid": os.getpid(), "idle-active": True, "seekable": True}
    commands, errors = [], []
    finished = threading.Event()

    def accept():
        socket = server.nextPendingConnection()

        def respond():
            lines = []
            while socket.canReadLine():
                message = json.loads(bytes(socket.readLine()))
                action, *args = message["command"]
                data = None
                if action == "get_property":
                    data = values.get(args[0])
                else:
                    commands.append(action)
                    if action == "loadfile":
                        values.update({"path": args[0], "idle-active": False, "time-pos": 0, "duration": 120})
                    elif action == "seek":
                        values["time-pos"] = float(args[0])
                    elif action == "set_property":
                        values[args[0]] = args[1]
                    elif action == "quit":
                        socket.disconnectFromServer()
                        return
                reply = dict(request_id=message["request_id"], error="success", data=data)
                lines.append(json.dumps(reply).encode() + b"\n")
            if lines:
                socket.write(b"".join(reversed(lines)))

        socket.readyRead.connect(respond)
        respond()

    def client():
        try:
            with tempfile.TemporaryDirectory() as tmp:
                settings = {"control_dir": tmp}
                first, second = PlayerManager(settings), PlayerManager(settings)
                first._write_player_json("\\\\.\\pipe\\" + name, os.getpid())
                path = Path(tmp) / "Тест 01.mkv"
                path.touch()
                try:
                    assert first.try_reconnect()
                    state = first.play(str(path), 38.5)
                    assert state["position"] == 38.5 and not state["paused"]
                    first.shutdown()
                    assert first.player_json.exists() and "quit" not in commands
                    assert second.try_reconnect() and second.state()["position"] == 38.5
                    expected = str(path).upper().replace("\\", "/")
                    state = second.command("seek", {"position": 50}, expected_path=expected)
                    assert state["position"] == 50
                    values["path"] = str(path.with_name("Тест 02.mkv"))
                    try:
                        second.command("seek", {"position": 12}, expected_path=expected)
                    except PlayerError as exc:
                        assert "сменился" in str(exc)
                    else:
                        raise AssertionError("obsolete seek accepted")
                    assert second.command("volume", {"value": 45})["volume"] == 45
                    second.quit()
                    assert not second.player_json.exists() and not second.state()["running"]
                    assert commands == ["loadfile", "seek", "set_property", "seek", "set_property", "quit"]
                finally:
                    first.shutdown()
                    second.shutdown()
                finished.set()
        except Exception as exc:
            errors.append(exc)
        finally:
            app.quit()

    server.newConnection.connect(accept)
    thread = threading.Thread(target=client, daemon=True)
    QTimer.singleShot(0, thread.start)
    QTimer.singleShot(15000, app.quit)
    app.exec()
    thread.join(timeout=1)
    server.close()
    if errors:
        raise errors[0]
    assert finished.is_set(), "lifecycle timed out"
    print("PASS resume, detach, reconnect, seek, stale action rejection, volume and quit")


if __name__ == "__main__":
    main()
