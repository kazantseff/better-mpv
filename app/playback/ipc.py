"""Thread-safe mpv JSON requests, saved addresses and named pipe lifetime."""

import ctypes
import json
import os
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from io import FileIO
from pathlib import Path
from typing import Any, TypedDict

from i18n import tr

IS_WINDOWS = os.name == "nt"
if IS_WINDOWS:
    import msvcrt
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _peek_named_pipe = _kernel32.PeekNamedPipe
    _peek_named_pipe.argtypes = [
        wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID,
        ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID
    ]
    _peek_named_pipe.restype = wintypes.BOOL
    _wait_named_pipe = _kernel32.WaitNamedPipeW
    _wait_named_pipe.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    _wait_named_pipe.restype = wintypes.BOOL
    _ERROR_FILE_NOT_FOUND = 2
    _ERROR_SEM_TIMEOUT = 121
    _ERROR_BROKEN_PIPE = 109
    _ERROR_PIPE_NOT_CONNECTED = 233

class PlayerError(Exception):
    pass

class IpcError(PlayerError):
    pass

class PipeBusyError(IpcError):
    """The named pipe exists but all instances are busy."""

class PendingRequest(TypedDict):
    event: threading.Event
    response: dict[str, Any] | None

class MpvIpc:
    """Asynchronous mpv JSON IPC client."""
    def __init__(self, pipe_path: str, name: str = "mpv"):
        self.pipe_path = pipe_path
        self.name = name
        self._file: FileIO | None = None
        self._reader: threading.Thread | None = None
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: dict[int, PendingRequest] = {}
        self._counter = 0
        self._wake_reader = threading.Event()
        self.closed = threading.Event()
        self.last_error: str | None = None

    def connect(self, timeout: float = 10.0) -> None:
        deadline = time.monotonic() + max(0.1, timeout)
        while True:
            # Specify milliseconds explicitly. Zero selects the server timeout.
            if IS_WINDOWS:
                if not _wait_named_pipe(self.pipe_path, 1):
                    err = ctypes.get_last_error()
                    if time.monotonic() >= deadline:
                        if err == _ERROR_SEM_TIMEOUT:
                            raise PipeBusyError(tr("Не удалось подключиться к mpv: канал занят"))
                        raise IpcError(tr("Не удалось подключиться к mpv: ошибка {}").format(err))
                    time.sleep(0.05)
                    continue
            try:
                self._file = open(self.pipe_path, "r+b", buffering=0)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise IpcError(tr("Не удалось подключиться к mpv: {}").format(exc)) from exc
                time.sleep(0.05)
        self._reader = threading.Thread(target=self._read_loop, name=f"ipc-{self.name}-reader", daemon=True)
        self._reader.start()

    def _consume(self, buffer: bytes, chunk: bytes) -> bytes:
        buffer += chunk
        while b"\n" in buffer:
            raw_line, buffer = buffer.split(b"\n", 1)
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                message = json.loads(raw_line.decode("utf-8", "replace"))
            except (ValueError, RecursionError):
                continue
            if not isinstance(message, dict):
                continue
            request_id = message.get("request_id")
            if type(request_id) is int:
                with self._pending_lock:
                    slot = self._pending.pop(request_id, None)
                if slot is not None:
                    slot["response"] = message
                    slot["event"].set()
        return buffer

    def _read_loop(self) -> None:
        # On synchronous Windows pipes a write queues behind any pending
        # read on the same handle. PeekNamedPipe lets us read only when
        # data is available, so the reader cannot block a concurrent
        # command waiting to write.
        if IS_WINDOWS:
            self._read_loop_windows()
            return
        buffer = b""
        file_obj = self._file
        try:
            while not self.closed.is_set() and file_obj is not None:
                try:
                    chunk = file_obj.read(4096)
                except (OSError, ValueError) as exc:
                    self.last_error = str(exc)
                    break
                if not chunk:
                    break
                buffer = self._consume(buffer, chunk)
        finally:
            self._mark_closed()

    def _read_loop_windows(self) -> None:
        buffer = b""
        try:
            if self._file is None:
                self._mark_closed()
                return
            fd = self._file.fileno()
            handle = msvcrt.get_osfhandle(fd)
        except (OSError, ValueError, AttributeError):
            self._mark_closed()
            return
        try:
            while not self.closed.is_set():
                available = wintypes.DWORD(0)
                ok = _peek_named_pipe(handle, None, 0, None, ctypes.byref(available), None)
                if not ok:
                    err = ctypes.get_last_error()
                    self.last_error = f"PeekNamedPipe error {err}"
                    break
                if available.value == 0:
                    # When idle, check only for disconnects and events.
                    # Writes wake the worker immediately.
                    with self._pending_lock:
                        waiting = bool(self._pending)
                    self._wake_reader.wait(0.002 if waiting else 0.1)
                    self._wake_reader.clear()
                    continue
                try:
                    chunk = os.read(fd, min(int(available.value), 65536))
                except OSError as exc:
                    self.last_error = f"read error: {exc}"
                    break
                if not chunk:
                    self.last_error = self.last_error or "eof"
                    break
                buffer = self._consume(buffer, chunk)
        finally:
            self._mark_closed()

    def _mark_closed(self) -> None:
        self.closed.set()
        self._wake_reader.set()
        with self._pending_lock:
            slots = list(self._pending.values())
            self._pending.clear()
        for slot in slots:
            slot["event"].set()

    def _exchange(self, commands: list[list[Any]], timeout: float) -> list[dict[str, Any]]:
        # Use distinct JSON requests and IDs with one write and a shared deadline.
        with self._pending_lock:
            if self.closed.is_set() or self._file is None:
                raise IpcError(tr("Канал mpv закрыт"))
            first = self._counter + 1
            self._counter += len(commands)
            slots: dict[int, PendingRequest] = {
                first + i: {"event": threading.Event(), "response": None}
                for i in range(len(commands))
            }
            self._pending.update(slots)
        try:
            payload = b"".join(
                json.dumps({"command": command, "request_id": key}, ensure_ascii=False).encode("utf-8") + b"\n"
                for key, command in zip(slots, commands))
            with self._write_lock:
                view = memoryview(payload)
                while view:
                    written = self._file.write(view)
                    if not written:
                        raise OSError("short write")
                    view = view[written:]
                self._wake_reader.set()

            deadline = time.monotonic() + timeout
            responses = []
            for slot in slots.values():
                if not slot["event"].wait(max(0.0, deadline - time.monotonic())):
                    raise IpcError(tr("Истекло время ожидания ответа mpv"))
                if slot["response"] is None:
                    raise IpcError(tr("Соединение с mpv прервано"))
                responses.append(slot["response"])
            return responses
        except (OSError, ValueError) as exc:
            self._mark_closed()
            raise IpcError(tr("Не удалось отправить команду mpv")) from exc
        finally:
            with self._pending_lock:
                for key in slots:
                    self._pending.pop(key, None)

    def send(self, command: list[Any], timeout: float = 5.0) -> dict[str, Any]:
        return self._exchange([command], timeout)[0]

    def get_properties(self, names: tuple[str, ...], timeout: float = 3.0) -> dict[str, Any]:
        responses = self._exchange([["get_property", name] for name in names], timeout)
        return {
            key: reply.get("data") if reply.get("error") == "success" else None
            for key, reply in zip(names, responses)
        }

    def command(self, command: list[Any], timeout: float = 5.0) -> Any:
        response = self.send(command, timeout=timeout)
        error = response.get("error")
        if error not in (None, "success"):
            raise IpcError(str(error))
        return response.get("data")

    def get_property(self, name: str, timeout: float = 3.0) -> Any:
        response = self.send(["get_property", name], timeout=timeout)
        if response.get("error") == "success":
            return response.get("data")
        return None

    def close(self) -> None:
        self._mark_closed()
        file_obj = self._file
        if file_obj is not None:
            try:
                file_obj.close()
            except OSError:
                pass

@dataclass(frozen=True, slots=True)
class PlayerAddress:
    path: Path

    def read(self) -> dict[str, Any] | None:
        try:
            with open(self.path, "r", encoding="utf-8-sig") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else None
        except (OSError, ValueError, RecursionError):
            return None

    def write(self, pipe: str, pid: int | None) -> None:
        with suppress(OSError):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(dict(pipe=pipe, pid=pid, started=int(time.time()))), encoding="utf-8")
            tmp.replace(self.path)

    def remove(self, pipe: str | None = None) -> None:
        with suppress(OSError):
            data = self.read() if pipe is not None else None
            if not data or data.get("pipe") == pipe:
                self.path.unlink(missing_ok=True)
