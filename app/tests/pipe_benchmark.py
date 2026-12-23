"""Time a real local Windows pipe with simulated mpv replies. Run from gui/."""
import json
import os
import statistics
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtNetwork import QLocalServer

sys.path.insert(0, str(Path.cwd()))
from player import MpvIpc, PlayerManager


def main():
    if os.name != "nt":
        raise SystemExit("Windows named pipes required")
    app = QCoreApplication([])
    server = QLocalServer()
    name = "better-mpv-test-" + uuid.uuid4().hex
    assert server.listen(name), server.errorString()
    data = {"path": "clip.mkv", "time-pos": 123.5, "duration": 456, "pid": 42,
            "track-list": [{"type": "audio", "lang": "ru", "id": 2, "selected": True}]}
    sizes, timings, errors = [], [], []

    def accept():
        socket = server.nextPendingConnection()

        def respond():
            lines = []
            while socket.canReadLine():
                message = json.loads(bytes(socket.readLine()))
                action, key = message["command"]
                assert action == "get_property"
                reply = {"request_id": message["request_id"], "data": data.get(key),
                         "error": "success" if key in data else "property unavailable"}
                lines.append(json.dumps(reply).encode() + b"\n")
            if lines:
                sizes.append(len(lines))
                socket.write(b"".join(reversed(lines)))

        socket.readyRead.connect(respond)
        respond()

    def client():
        ipc = MpvIpc("\\\\.\\pipe\\" + name)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                player = PlayerManager({"control_dir": tmp})
                ipc.connect(timeout=2)
                for _ in range(20):
                    start = time.perf_counter()
                    state = player._query_state(ipc)
                    timings.append((time.perf_counter() - start) * 1000)
                    assert state["position"] == 123.5 and state["duration"] == 456
                    assert state["tracks"][0]["selected"] and state["sid"] == "no"
                assert not ipc._pending
        except Exception as exc:
            errors.append(exc)
        finally:
            ipc.close()
            app.quit()

    server.newConnection.connect(accept)
    thread = threading.Thread(target=client, daemon=True)
    QTimer.singleShot(0, thread.start)
    QTimer.singleShot(20000, app.quit)
    app.exec()
    thread.join(timeout=1)
    server.close()
    if errors:
        raise errors[0]
    assert len(timings) == 20
    print(f"{len(timings)} snapshots, {sum(sizes)} properties, {len(sizes)} reply batches, "
          f"median {statistics.median(timings):.2f} ms")


if __name__ == "__main__":
    main()
