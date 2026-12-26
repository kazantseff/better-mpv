"""mpv JSON IPC. The desktop UI supplies a persistent child HWND for library
playback. Independently opened F9 sessions keep their own window and lifetime.
"""
from __future__ import annotations

from i18n import tr
import copy
import ctypes
import json
import math
import os
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

IS_WINDOWS = os.name == "nt"
LEVEL_LABEL = "center_levels"
LEVEL_FILTER = (f"@{LEVEL_LABEL}:lavfi=[acompressor=threshold=0.063:ratio=4:attack=5:"
                "release=300:makeup=2.5:knee=2:link=maximum:detection=rms,"
                "alimiter=limit=0.89:attack=5:release=80:level=false:latency=1]")
SUB_DEFAULTS = {"sub-font": "Segoe UI", "sub-font-size": 40, "sub-color": "#FFFFFF",
                "sub-outline-size": 2, "sub-pos": 96, "sub-ass-override": "force"}
FILE_ACTIONS = frozenset({"boost", "speed", "levels", "sub_style", "sub_delay", "seek", "seek_by", "audio", "subtitle", "night_plan", "visibility", "subtitles_toggle", "skip_accept", "skip_cancel", "next_episode"})
# Общий канал вручную запущенного mpv: его открывает open_gui.lua при F9,
# чтобы центр мог подключиться к уже идущему просмотру.
EXTERNAL_IPC_PIPE = r"\\.\pipe\better-mpv-gui"

if IS_WINDOWS:
    import msvcrt
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _peek_named_pipe = _kernel32.PeekNamedPipe
    _peek_named_pipe.argtypes = [
        wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD, wintypes.LPVOID,
        ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID,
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
    """Канал существует, но все экземпляры заняты."""


class MpvIpc:
    """Минимальный асинхронный клиент JSON IPC mpv."""

    def __init__(self, pipe_path: str, name: str = "mpv"):
        self.pipe_path = pipe_path
        self.name = name
        self._file = None
        self._reader: threading.Thread | None = None
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: dict[int, dict[str, Any]] = {}
        self._counter = 0
        self._wake_reader = threading.Event()
        self.closed = threading.Event()
        self.last_error: str | None = None

    def connect(self, timeout: float = 10.0) -> None:
        deadline = time.monotonic() + max(0.1, timeout)
        while True:
            # Явное значение в миллисекундах. Ноль означает таймаут сервера.
            if IS_WINDOWS:
                if not _wait_named_pipe(self.pipe_path, 1):
                    err = ctypes.get_last_error()
                    if time.monotonic() >= deadline:
                        if err == _ERROR_SEM_TIMEOUT:
                            raise PipeBusyError(tr("Не удалось подключиться к mpv: канал занят"))
                        raise IpcError(tr('Не удалось подключиться к mpv: ошибка {}').format(err))
                    time.sleep(0.05)
                    continue
            try:
                self._file = open(self.pipe_path, "r+b", buffering=0)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise IpcError(tr('Не удалось подключиться к mpv: {}').format(exc)) from exc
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
        # На Windows синхронный named pipe не допускает одновременные ReadFile и
        # WriteFile на одном handle (запись встаёт в очередь за чтением).
        # Поэтому читаем только тогда, когда PeekNamedPipe сообщает о данных:
        # в этот момент никакого незавершённого чтения нет, и send() не блокируется.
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
                    # Пока нет запросов, проверяем только обрыв канала и события.
                    # Запись будит поток сразу, без ожидания системного таймера.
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
        # Отдельный JSON и request_id для каждой команды, общая запись и срок ожидания.
        with self._pending_lock:
            if self.closed.is_set() or self._file is None:
                raise IpcError(tr("Канал mpv закрыт"))
            first = self._counter + 1
            self._counter += len(commands)
            slots = {first + i: {"event": threading.Event(), "response": None}
                     for i in range(len(commands))}
            self._pending.update(slots)
        try:
            payload = b"".join(
                json.dumps({"command": command, "request_id": key}, ensure_ascii=False).encode("utf-8") + b"\n"
                for key, command in zip(slots, commands)
            )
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
        return {key: reply.get("data") if reply.get("error") == "success" else None
                for key, reply in zip(names, responses)}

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


def resolve_mpv_exe(configured: str | None = None) -> str:
    candidate = (configured or os.environ.get("BETTER_MPV_MPV_EXE") or os.environ.get("MPV_EXE") or "").strip()
    if candidate and os.path.isfile(candidate):
        return candidate
    for name in ("mpv.exe", "mpv", "mpv.com"):
        found = shutil.which(name)
        if found:
            if found.lower().endswith("mpv.com"):
                sibling = os.path.join(os.path.dirname(found), "mpv.exe")
                if os.path.isfile(sibling):
                    return sibling
            return found
    if candidate:
        return candidate
    raise PlayerError(tr("mpv.exe не найден (укажите --mpv-exe или добавьте mpv в PATH)"))


def default_state() -> dict[str, Any]:
    return {
        "running": False,
        "connected": False,
        "idle": True,
        "path": "",
        "filename": "",
        "media_title": "",
        "position": 0.0,
        "duration": 0.0,
        "paused": False,
        "speed": 1.0,
        "volume": 100.0,
        "mute": False,
        "aid": "no",
        "sid": "no",
        "vid": "no",
        "sub_visibility": False,
        "tracks": [],
        "vf_active": False,
        "af_night": False,
        "sleep_active": False,
        "sleep_remaining": 0,
        "intro_skip_active": False,
        "intro_skip_kind": "",
        "watch_time": False,
        "playlist_pos": -1,
        "playlist_count": 0,
        "pid": None,
    }


def _number(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or isinstance(value, bool):
            return default
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _has_label(filters: Any, label: str) -> bool:
    if not isinstance(filters, list):
        return False
    for item in filters:
        if isinstance(item, dict) and item.get("label") == label and item.get("enabled", True) is not False:
            return True
    return False


class PlayerManager:
    def __init__(
        self,
        settings: dict[str, Any],
        mpv_exe: str | None = None,
        extra_args: list[str] | None = None,
        logger: Any = None,
        external_pipe: str | None = None,
    ):
        self.settings = settings
        self.control_dir = Path(settings["control_dir"])
        self.player_json = self.control_dir / "player.json"
        self.mpv_exe = mpv_exe or ""
        self.extra_args = list(extra_args or [])
        self.external_pipe = external_pipe
        self.video_handle: int | None = None
        self.logger = logger
        self._lock = threading.RLock()
        self._state_lock = threading.Lock()
        self._state: dict[str, Any] = default_state()
        self._state_revision = 0
        self._before_boost = None
        self._process: subprocess.Popen[bytes] | None = None
        self._ipc: MpvIpc | None = None
        self._pipe_path: str | None = None
        self._mpv_pid: int | None = None
        self._generation = 0
        self._monitor: threading.Thread | None = None
        self._closed = threading.Event()
        self._expected_exit = False

    # ---------- логирование ----------

    def _log(self, message: str) -> None:
        if self.logger is not None:
            try:
                self.logger.info("player: " + message)
            except Exception:  # noqa: BLE001
                pass

    # ---------- сохранённый экземпляр ----------

    def _read_player_json(self) -> dict[str, Any] | None:
        try:
            with open(self.player_json, "r", encoding="utf-8-sig") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else None
        except (OSError, ValueError, RecursionError):
            return None

    def _write_player_json(self, pipe: str, pid: int | None) -> None:
        try:
            self.control_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.player_json.with_suffix(".json.tmp")
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump({"pipe": pipe, "pid": pid, "started": int(time.time())}, handle)
            os.replace(tmp, self.player_json)
        except OSError:
            pass

    def _remove_player_json(self, pipe: str | None = None) -> None:
        try:
            if pipe is not None:
                data = self._read_player_json()
                if data and data.get("pipe") != pipe:
                    return
            self.player_json.unlink()
        except OSError:
            pass

    def _send_language(self, ipc: MpvIpc) -> None:
        if "language" in self.settings:
            ipc.send(["set_property", "user-data/better_mpv/language", self.settings["language"]])

    def _attach_ipc_locked(
        self, ipc: MpvIpc, pipe: str, saved: dict[str, Any] | None, *, remember: bool = False,
    ) -> bool:
        initial = self._query_state(ipc)
        self._send_language(ipc)
        pid = initial["pid"]
        self._ipc = ipc
        self._pipe_path = pipe
        self._process = None
        self._expected_exit = False
        self._mpv_pid = int(pid) if isinstance(pid, (int, float)) else (saved or {}).get("pid")
        self._generation += 1
        gen = self._generation
        self._store_state(initial)
        if remember:
            self._write_player_json(pipe, self._mpv_pid)
        monitor = threading.Thread(target=self._monitor_loop, args=(ipc, gen), name="mpv-monitor", daemon=True)
        self._monitor = monitor
        self._log(f"reconnected to mpv pid={self._mpv_pid}")
        monitor.start()
        return True

    def try_reconnect(self, *, launching: bool = False) -> bool:
        """Подключиться к уже запущенному mpv.

        Сначала проверяется адрес из player.json (экземпляр, запущенный
        центром), затем — общий канал, который open_gui.lua открывает
        вручную запущенному mpv при нажатии F9.
        """
        with self._lock:
            if self._closed.is_set():
                return False
            if self._ipc is not None and not self._ipc.closed.is_set():
                return True
            saved = self._read_player_json()
            saved_pipe = ""
            if saved and isinstance(saved.get("pipe"), str) and saved["pipe"] and "\x00" not in saved["pipe"]:
                saved_pipe = saved["pipe"]
            candidates: list[tuple[str, dict[str, Any] | None, bool]] = []
            if saved_pipe:
                candidates.append((saved_pipe, saved, False))
            external = self.external_pipe
            if external and external != saved_pipe:
                candidates.append((external, None, True))
            for pipe, meta, is_external in candidates:
                ipc = MpvIpc(pipe, name="mpv-reconnect")
                try:
                    ipc.connect(timeout=0.8)
                except PipeBusyError:
                    ipc.close()
                    if launching and not is_external:
                        raise
                    continue
                except PlayerError:
                    ipc.close()
                    if not is_external:
                        self._remove_player_json(pipe)
                    continue
                try:
                    return self._attach_ipc_locked(ipc, pipe, meta, remember=is_external)
                except PlayerError as exc:
                    # Канал открылся, но плеер мог задержать ответ при загрузке.
                    # Оставляем его адрес для следующей попытки.
                    ipc.close()
                    if launching and not is_external:
                        raise PlayerError(tr("mpv не ответил. Повторите попытку подключения.")) from exc
                    continue
            return False

    # ---------- запуск ----------

    def _new_pipe_name(self) -> str:
        token = secrets.token_hex(5)
        if IS_WINDOWS:
            return rf"\\.\pipe\better-mpv-gui-{os.getpid()}-{token}"
        return os.path.join(str(self.control_dir), f"mpv-{os.getpid()}-{token}.sock")

    def _build_args(self, exe: str, pipe: str) -> list[str]:
        """Собирает аргументы mpv в один --script-opts.

        mpv хранит script-opts как key-value список: несколько одноимённых
        --script-opts в командной строке могут перезаписать друг друга.
        Поэтому все наши и дополнительные script-opts объединяются в одну
        строку, а autoload=no идёт первым (доп. аргументы могут его переопределить).
        """
        script_opts = ["resume_last-autoload=no"]
        cleaned: list[str] = []
        extra = list(self.extra_args)
        index = 0
        while index < len(extra):
            arg = extra[index]
            if isinstance(arg, str) and arg.startswith("--script-opts="):
                value = arg.split("=", 1)[1].strip()
                if value:
                    script_opts.append(value)
                index += 1
            elif arg == "--script-opts" and index + 1 < len(extra):
                value = str(extra[index + 1]).strip()
                if value:
                    script_opts.append(value)
                index += 2
            else:
                cleaned.append(arg)
                index += 1
        if "features" in self.settings:
            script_opts.append("intro_skip-enabled=" + ("yes" if self.settings["features"]["intro"] else "no"))
        args = [
            exe,
            f"--input-ipc-server={pipe}",
            "--force-window=yes",
            "--idle=yes",
            "--resume-playback=no",
            "--script-opts=" + ",".join(script_opts),
        ]
        args.extend(cleaned)
        if self.video_handle is not None:
            if not 0 < self.video_handle <= 0xFFFFFFFF:
                raise PlayerError(tr("Недоступна область видео"))
            args.extend([f"--wid={self.video_handle}", "--fullscreen=no", "--osc=no",
                         "--input-cursor=no", "--input-vo-keyboard=no"])
        return args

    def launch(self) -> dict[str, Any]:
        with self._lock:
            if self._closed.is_set():
                raise PlayerError(tr("Центр управления закрывается"))
            if self._ipc is not None and not self._ipc.closed.is_set():
                if self.video_handle is None or self._process is not None:
                    return self.state()
                # A library selection replaces playback in the connected F9
                # session. Never send the new title to a standalone window.
                self.quit()
            # Возможно, mpv уже работает: свой из player.json или вручную
            # запущенный с общим каналом (F9/open_gui.lua).
            if self.video_handle is None and self.try_reconnect(launching=True):
                return self.state()

            exe = resolve_mpv_exe(self.mpv_exe)
            pipe = self._new_pipe_name()
            args = self._build_args(exe, pipe)

            creationflags = 0
            if IS_WINDOWS:
                creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                process = subprocess.Popen(
                    args,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                )
            except OSError as exc:
                raise PlayerError(tr('Не удалось запустить mpv: {}').format(exc)) from exc

            # Сохранить канал до длительного ожидания IPC, в том числе если
            # центр закрывают прямо во время запуска плеера.
            self._write_player_json(pipe, process.pid)
            ipc = MpvIpc(pipe, name="mpv")
            try:
                ipc.connect(timeout=12.0)
                self._send_language(ipc)
                # Убеждаемся, что IPC отвечает до возврата состояния.
                initial = self._query_state(ipc)
            except PlayerError as exc:
                ipc.close()
                self._remove_player_json(pipe)
                try:
                    process.terminate()
                except OSError:
                    pass
                raise PlayerError(tr('mpv запущен, но IPC недоступен: {}').format(exc)) from exc

            initial["embedded"] = self.video_handle is not None
            self._process = process
            self._ipc = ipc
            self._pipe_path = pipe
            self._expected_exit = False
            self._mpv_pid = process.pid
            self._generation += 1
            gen = self._generation
            self._store_state(initial)
            monitor = threading.Thread(target=self._monitor_loop, args=(ipc, gen), name="mpv-monitor", daemon=True)
            self._monitor = monitor
            self._log(f"launched mpv pid={process.pid}")
            monitor.start()
            return self.state()

    # ---------- мониторинг и состояние ----------

    def _store_state(self, state: dict[str, Any]) -> None:
        with self._state_lock:
            self._state = state
            self._state_revision += 1

    def _query_state(self, ipc: MpvIpc) -> dict[str, Any]:
        prop = ipc.get_properties((
            "sub-delay", "user-data/night-next", "path", "filename", "media-title", "idle-active", "time-pos", "duration",
            "speed", "volume", "track-list", "user-data/better_mpv/sleep_remaining",
            "playlist-pos", "playlist-count", "pid", "aid", "sid", "vid", "pause", "mute",
            "sub-visibility", "vf", "af", "user-data/better_mpv/sleep_active",
            "user-data/better_mpv/intro_skip_active", "user-data/better_mpv/intro_skip_kind",
            "user-data/better_mpv/watch_time",
        )).get

        path = prop("path")
        if not isinstance(path, str):
            path = ""
        filename = prop("filename")
        if not isinstance(filename, str):
            filename = ""
        media_title = prop("media-title")
        if not isinstance(media_title, str):
            media_title = ""
        idle = bool(prop("idle-active")) or path == ""
        position = max(0.0, _number(prop("time-pos"), 0.0))
        duration = max(0.0, _number(prop("duration"), 0.0))
        volume = _number(prop("volume"), 100.0)
        tracks_raw = prop("track-list")
        tracks: list[dict[str, Any]] = []
        if isinstance(tracks_raw, list):
            for track in tracks_raw:
                if not isinstance(track, dict) or track.get("type") not in ("audio", "sub"):
                    continue
                tracks.append({
                    "id": track.get("id"),
                    "type": track.get("type"),
                    "lang": track.get("lang") or "",
                    "title": track.get("title") or "",
                    "selected": bool(track.get("selected")),
                    "external": bool(track.get("external")),
                    "default": bool(track.get("default")),
                    "forced": bool(track.get("forced")),
                    "codec": track.get("codec") or "",
                })

        sleep_remaining = prop("user-data/better_mpv/sleep_remaining")
        playlist_pos = prop("playlist-pos")
        playlist_count = prop("playlist-count")
        pid = prop("pid")
        aid, sid, vid = prop("aid"), prop("sid"), prop("vid")

        return {
            "embedded": self.video_handle is not None and self._process is not None,
            "night": prop("user-data/night-next"),
            "running": True,
            "connected": not ipc.closed.is_set(),
            "idle": idle,
            "path": path,
            "filename": filename,
            "media_title": media_title,
            "position": position,
            "duration": duration,
            "paused": bool(prop("pause")),
            "speed": _number(prop("speed"), 1.0),
            "volume": volume,
            "mute": bool(prop("mute")),
            "aid": aid if aid is not None else "no",
            "sid": sid if sid is not None else "no",
            "vid": vid if vid is not None else "no",
            "sub_visibility": bool(prop("sub-visibility")),
            "tracks": tracks,
            "vf_active": _has_label(prop("vf"), "censor_blur"),
            "levels": _has_label(prop("af"), LEVEL_LABEL),
            "delay": _number(prop("sub-delay")),
            "af_night": _has_label(prop("af"), self.settings.get("comfort", {}).get("night_filter_label") or "night_mode"),
            "sleep_active": bool(prop("user-data/better_mpv/sleep_active")),
            "sleep_remaining": max(0, int(_number(sleep_remaining, 0.0))),
            "intro_skip_active": bool(prop("user-data/better_mpv/intro_skip_active")),
            "intro_skip_kind": str(prop("user-data/better_mpv/intro_skip_kind") or ""),
            "watch_time": bool(prop("user-data/better_mpv/watch_time")),
            "playlist_pos": int(_number(playlist_pos, -1)),
            "playlist_count": int(_number(playlist_count)),
            "pid": int(_number(pid)) or self._mpv_pid,
        }

    def _refresh_now(self, ipc: MpvIpc) -> dict[str, Any]:
        state = self._query_state(ipc)
        if self._ipc is ipc:
            self._store_state(state)
        return state

    def _monitor_loop(self, ipc: MpvIpc, generation: int) -> None:
        failures = 0
        reason = "loop finished"
        try:
            while not self._closed.is_set() and self._generation == generation and not ipc.closed.is_set():
                with self._state_lock:
                    revision = self._state_revision
                try:
                    state = self._query_state(ipc)
                except PlayerError as exc:
                    failures += 1
                    reason = f"query error {failures}: {exc}"
                    if self._closed.is_set() or self._generation != generation:
                        return
                    process = self._process
                    if ipc.closed.is_set() or (process is not None and process.poll() is not None):
                        break
                    if failures >= 8:
                        break
                    self._closed.wait(0.25)
                    continue
                failures = 0
                if self._generation != generation:
                    return
                with self._state_lock:
                    # За время опроса команда могла уже опубликовать более свежий снимок.
                    if self._state_revision == revision and self._generation == generation:
                        self._state = state
                        self._state_revision += 1
                self._closed.wait(0.25)
            if reason == "loop finished":
                reason = "ipc closed: " + str(ipc.last_error or "EOF")
        finally:
            if not self._closed.is_set() and self._generation == generation and not self._expected_exit:
                self._log(f"mpv monitor finished: {reason} (last_error={ipc.last_error!r})")
            with self._lock:
                if self._generation == generation and not self._closed.is_set():
                    self._disconnect_locked(ipc, keep_address=failures >= 8 and not ipc.closed.is_set())

    def _disconnect_locked(self, ipc: MpvIpc, *, keep_address: bool = False) -> None:
        if self._ipc is ipc:
            pipe = self._pipe_path
            ipc.close()
            self._ipc = None
            self._before_boost = None
            self._process = None
            self._pipe_path = None
            self._mpv_pid = None
            self._expected_exit = False
            if not keep_address:
                self._remove_player_json(pipe)
            self._store_state(default_state())
            self._generation += 1

    def state(self) -> dict[str, Any]:
        # Долгие connect/loadfile/quit держат _lock. UI может показывать
        # последний целый снимок до завершения операции, не ожидая IPC.
        if not self._lock.acquire(blocking=False):
            with self._state_lock:
                return copy.deepcopy(self._state)
        try:
            with self._state_lock:
                snapshot = copy.deepcopy(self._state)
            process = self._process
            if process is not None and process.poll() is not None and self._ipc is not None:
                # Процесс завершился, но монитор ещё не успел прибраться.
                ipc = self._ipc
                self._disconnect_locked(ipc)
                return default_state()
            if self._ipc is None:
                snapshot["running"] = False
                snapshot["connected"] = False
            return snapshot
        finally:
            self._lock.release()

    # ---------- управление воспроизведением ----------

    def _require_ipc(self) -> MpvIpc:
        ipc = self._ipc
        if ipc is None or ipc.closed.is_set():
            raise PlayerError(tr("mpv не запущен"))
        return ipc

    def play(self, path: str, position: float = 0.0, autoplay: bool = True) -> dict[str, Any]:
        path = str(path or "")
        if not path or not os.path.isfile(path):
            raise PlayerError(tr("Файл не найден"))
        self.launch()
        with self._lock:
            ipc = self._require_ipc()
            try:
                self._end_boost(ipc)
                ipc.command(["loadfile", path, "replace"], timeout=8.0)
                deadline = time.monotonic() + 12.0
                loaded = False
                last_state = default_state()
                while time.monotonic() < deadline:
                    try:
                        last_state = self._refresh_now(ipc)
                    except PlayerError:
                        break
                    if (not last_state.get("idle") and
                            os.path.normcase(os.path.normpath(last_state.get("path") or "")) ==
                            os.path.normcase(os.path.normpath(path))):
                        if last_state.get("duration") or ipc.get_property("file-format"):
                            loaded = True
                            break
                    time.sleep(0.08)
                if not loaded:
                    raise PlayerError(tr("mpv не открыл файл вовремя"))

                target = max(0.0, _number(position))
                duration = float(last_state.get("duration") or 0.0)
                if duration > 0 and target >= duration:
                    target = 0.0
                if target >= 0.05:
                    seekable = ipc.get_property("seekable")
                    if seekable or (seekable is None and duration > 0):
                        self._check_path(ipc, path)
                        ipc.command(["seek", f"{target:.3f}", "absolute+exact"], timeout=5.0)
                ipc.command(["set_property", "pause", not autoplay], timeout=3.0)
                time.sleep(0.08)
                return self._refresh_now(ipc)
            except PlayerError as exc:
                if not isinstance(exc, IpcError):
                    raise
                raise PlayerError(tr('Ошибка управления mpv: {}').format(exc)) from exc

    @staticmethod
    def _check_path(ipc: MpvIpc, path: str | None) -> None:
        # Монитор опрашивает mpv с интервалом. Перед действием сверяем
        # файл на момент нажатия с самим плеером.
        current = ipc.get_property("path")
        if not path or not isinstance(current, str) or not current:
            raise PlayerError(tr("Файл в плеере уже сменился"))
        if path == current:
            return
        if "://" in path or os.path.normcase(os.path.normpath(path)) != os.path.normcase(os.path.normpath(current)):
            raise PlayerError(tr("Файл в плеере уже сменился"))

    def command(self, action: str, params: dict[str, Any] | None = None, *,
                expected_path: str | None = None) -> dict[str, Any]:
        params = params or {}
        with self._state_lock:
            path = self._state.get("path") if expected_path is None else expected_path
        with self._lock:
            if self._closed.is_set():
                raise PlayerError(tr("Центр управления закрывается"))
            ipc = self._require_ipc()
            try:
                if action in FILE_ACTIONS:
                    self._check_path(ipc, path)
                self._dispatch(ipc, action, params)
                time.sleep(0.04)
                return self._refresh_now(ipc)
            except IpcError as exc:
                raise PlayerError(tr('Команда «{}» не выполнена: {}').format(action, exc)) from exc

    def set_media_title(self, expected_path: str, title: str) -> bool:
        """Показать реальное название файла в mpv (окно, uosc, media-title).

        Используется file-local-options: при загрузке следующего файла mpv сам
        сбрасывает переопределение, поэтому чужие/внешние файлы не затронуты.
        """
        text = str(title or "").strip()
        if not text or not expected_path:
            return False
        with self._lock:
            if self._closed.is_set():
                return False
            ipc = self._ipc
            if ipc is None or ipc.closed.is_set():
                return False
            try:
                self._check_path(ipc, expected_path)
                ipc.command(
                    ["set_property", "file-local-options/force-media-title", text],
                    timeout=2.0,
                )
                return True
            except PlayerError:
                return False

    def _end_boost(self, ipc):
        if self._before_boost is not None:
            ipc.command(["set_property", "speed", self._before_boost])
            self._before_boost = None

    def _dispatch(self, ipc: MpvIpc, action: str, params: dict[str, Any]) -> None:
        if action == "language":
            self._send_language(ipc)
        elif action == "keypress":
            ipc.command(["keypress", params["key"]])
        elif action == "play_pause":
            ipc.command(["cycle", "pause"])
        elif action == "pause":
            ipc.command(["set_property", "pause", bool(params.get("paused"))])
        elif action == "speed":
            value = _number(params.get("value"))
            if not 0.5 <= value <= 3:
                raise PlayerError(tr("Введите скорость от 0,5 до 3"))
            ipc.command(["set_property", "speed", value])
            self._before_boost = None
        elif action == "boost":
            if self._before_boost is None:
                previous = _number(ipc.get_property("speed"), 1.0)
                if previous < 3:
                    ipc.command(["set_property", "speed", 2.0 if previous < 2 else 3.0])
                    self._before_boost = previous
        elif action == "end_boost":
            self._end_boost(ipc)
        elif action == "seek":
            position = max(0.0, _number(params.get("position"), 0.0))
            ipc.command(["seek", f"{position:.3f}", "absolute+exact"])
        elif action == "seek_by":
            delta = _number(params.get("delta"), 0.0)
            ipc.command(["seek", f"{delta:.3f}", "relative+exact"])
        elif action == "volume":
            value = max(0.0, min(200.0, _number(params.get("value"), 100.0)))
            ipc.command(["set_property", "volume", round(value, 2)])
        elif action == "volume_by":
            # Apply repeats against mpv's current volume, even between UI updates.
            ipc.command(["add", "volume", _number(params.get("delta"), 0.0)])
        elif action == "mute_toggle":
            ipc.command(["cycle", "mute"])
        elif action == "audio":
            track_id = int(_number(params.get("id"), 0))
            if track_id <= 0:
                raise PlayerError(tr("Некорректная аудиодорожка"))
            ipc.command(["set_property", "aid", track_id])
        elif action == "subtitle":
            raw_id = params.get("id")
            if raw_id in (None, "", 0, "0", "no", "off", False):
                ipc.command(["set_property", "sid", "no"])
            else:
                track_id = int(_number(raw_id, 0))
                if track_id <= 0:
                    raise PlayerError(tr("Некорректная дорожка субтитров"))
                ipc.command(["set_property", "sid", track_id])
                ipc.command(["set_property", "sub-visibility", True])
        elif action == "night_plan":
            ipc.command(["script-message", "night-plan", params["current"], params["path"],
                         params["label"], str(params["position"])])
        elif action in ("night-cancel", "night-play"):
            ipc.command(["script-message", action])
        elif action == "visibility":
            ipc.command(["set_property", "sub-visibility", params["visible"]])
        elif action == "subtitles_toggle":
            ipc.command(["cycle", "sub-visibility"])
        elif action == "blur":
            ipc.command(["script-binding", "censor-blur-toggle"])
        elif action == "levels":
            filters = ipc.get_property("af")
            enable = params["enabled"]
            if enable and _has_label(filters, self.settings.get("comfort", {}).get("night_filter_label") or "night_mode"):
                raise PlayerError(tr("Сначала отключите ночной режим"))
            if enable != _has_label(filters, LEVEL_LABEL):
                ipc.command(["af", "add" if enable else "remove", LEVEL_FILTER if enable else "@" + LEVEL_LABEL])
                if _has_label(ipc.get_property("af"), LEVEL_LABEL) != enable:
                    raise PlayerError(tr("mpv не применил нормализацию"))
        elif action == "sub_delay":
            ipc.command(["set_property", "file-local-options/sub-delay", str(params["delay"])])
        elif action == "sub_style":
            self._apply_subtitles(ipc, params["style"])
        elif action == "night":
            ipc.command(["script-binding", "comfort-night-mode"])
        elif action == "sleep":
            ipc.command(["script-binding", "comfort-sleep-timer"])
        elif action == "skip_accept":
            ipc.command(["script-message", "intro-skip-accept"])
        elif action == "skip_cancel":
            ipc.command(["script-message", "intro-skip-cancel"])
        elif action == "next_episode":
            ipc.command(["script-message", "next-episode"])
        else:
            raise PlayerError(tr('Неизвестное действие: {}').format(action))

    def clear_osd(self) -> bool:
        """Убрать OSD-сообщение в подключённом mpv (например, зависшее от старого скрипта)."""
        with self._lock:
            ipc = self._ipc
            if ipc is None or ipc.closed.is_set():
                return False
            try:
                ipc.command(["show-text", "", "0"], timeout=1.0)
                return True
            except PlayerError:
                return False

    def _apply_subtitles(self, ipc, style):
        # Preserve the loaded file's own style, even across a control center reconnect.
        tag = "user-data/center-sub-defaults"
        path = ipc.get_property("path")
        baseline = ipc.get_property(tag)
        if not isinstance(baseline, dict) or baseline.get("path") != path:
            if not style:
                return
            baseline = dict(path=path, values=ipc.get_properties(tuple(SUB_DEFAULTS)))
            ipc.command(["set_property", tag, baseline])
        values = style or baseline["values"]
        try:
            for name in SUB_DEFAULTS:
                if values.get(name) is not None:
                    self._check_path(ipc, path)
                    ipc.command(["set_property", "file-local-options/" + name, str(values[name])])
        except IpcError:
            self._check_path(ipc, path)
            for name in SUB_DEFAULTS:
                if baseline["values"].get(name) is not None:
                    ipc.send(["set_property", "file-local-options/" + name, str(baseline["values"][name])])
            raise
        if not style:
            ipc.command(["set_property", tag, {}])

    def quit(self) -> None:
        with self._lock:
            ipc = self._ipc
            process = self._process
            if ipc is None:
                return
            self._expected_exit = True
            try:
                ipc.command(["quit"], timeout=2.0)
            except PlayerError:
                pass
            try:
                if process is None:
                    if not ipc.closed.wait(2.5):
                        raise PlayerError(tr("Не удалось закрыть mpv"))
                else:
                    # Канал может закрыться до сохранения состояния и выхода mpv.
                    try:
                        process.wait(timeout=2.5)
                    except subprocess.TimeoutExpired:
                        process.terminate()
                        process.wait(timeout=2.0)
            except (PlayerError, OSError, subprocess.TimeoutExpired) as exc:
                self._expected_exit = False
                raise PlayerError(tr("Не удалось закрыть mpv")) from exc
            if self._ipc is ipc:
                self._disconnect_locked(ipc)

    def shutdown(self, terminate: bool = False) -> None:
        """Only detached, standalone sessions may keep playing on exit."""
        self._closed.set()
        if terminate:
            self.quit()
            return
        if not self._lock.acquire(blocking=False):
            # Дождаться текущей команды вне потока интерфейса.
            # A launch in progress may still assign _process. Keep the cleanup
            # thread alive until it can stop the child under the same lock.
            threading.Thread(target=self._detach, name="mpv-detach",
                             daemon=self.video_handle is None).start()
            return
        try:
            self._detach()
        finally:
            self._lock.release()

    def _detach(self) -> None:
        with self._lock:
            if self.video_handle is not None and self._process is not None:
                self.quit()
                return
            ipc = self._ipc
            if ipc is not None:
                # Не закрываем mpv: только отключаем IPC. player.json остаётся
                # для переподключения следующим запуском центра.
                ipc.close()
            self._ipc = None
            self._before_boost = None
            self._process = None
            self._pipe_path = None
            self._generation += 1
            self._store_state(default_state())
