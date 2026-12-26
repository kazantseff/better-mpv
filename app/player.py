"""mpv JSON IPC. The desktop UI supplies a persistent child HWND for library
playback. Independently opened F9 sessions keep their own window and lifetime.
"""

from __future__ import annotations

import copy
import json
import os
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from i18n import tr
from playback.commands import FILE_ACTIONS as FILE_ACTIONS
from playback.commands import LEVEL_FILTER as LEVEL_FILTER
from playback.commands import LEVEL_LABEL, PlayerCommands
from playback.commands import SUB_DEFAULTS as SUB_DEFAULTS
from playback.ipc import IS_WINDOWS, IpcError, MpvIpc, PipeBusyError, PlayerError
from playback.state import PlayerState, default_state, number, read_snapshot

# F9 in a manually started mpv opens this shared pipe through
# open_gui.lua so the app can attach to ongoing playback.
EXTERNAL_IPC_PIPE = r"\\.\pipe\better-mpv-gui"


def resolve_mpv_exe(configured: str | None = None) -> str:
    candidate = (
        configured or os.environ.get("BETTER_MPV_MPV_EXE") or os.environ.get("MPV_EXE") or ""
    ).strip()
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


class PlayerManager(PlayerCommands):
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

    # Logging

    def _log(self, message: str) -> None:
        if self.logger is not None:
            try:
                self.logger.info("player: " + message)
            except (OSError, RuntimeError):
                pass

    # Saved player instance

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

    def _attach_ipc_locked(
        self,
        ipc: MpvIpc,
        pipe: str,
        saved: dict[str, Any] | None,
        *,
        remember: bool = False,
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
        monitor = threading.Thread(
            target=self._monitor_loop, args=(ipc, gen), name="mpv-monitor", daemon=True
        )
        self._monitor = monitor
        self._log(f"reconnected to mpv pid={self._mpv_pid}")
        monitor.start()
        return True

    def try_reconnect(self, *, launching: bool = False) -> bool:
        """Try the saved player.json address first, then the shared pipe opened by F9."""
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
                    # The pipe may respond slowly while loading a file.
                    # Keep the address for another attempt.
                    ipc.close()
                    if launching and not is_external:
                        raise PlayerError(tr("mpv не ответил. Повторите попытку подключения.")) from exc
                    continue
            return False

    # Startup

    def _new_pipe_name(self) -> str:
        token = secrets.token_hex(5)
        if IS_WINDOWS:
            return rf"\\.\pipe\better-mpv-gui-{os.getpid()}-{token}"
        return os.path.join(str(self.control_dir), f"mpv-{os.getpid()}-{token}.sock")

    def _build_args(self, exe: str, pipe: str) -> list[str]:
        """Combine script options in one argument to prevent overwrites. Extra options can override autoload=no."""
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
            script_opts.append(
                "intro_skip-enabled=" + ("yes" if self.settings["features"]["intro"] else "no")
            )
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
            args.extend(
                [
                    f"--wid={self.video_handle}",
                    "--fullscreen=no",
                    "--osc=no",
                    "--input-cursor=no",
                    "--input-vo-keyboard=no",
                ]
            )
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
            # Check for an existing saved instance or an external
            # player with a shared F9 pipe before launching.
            if self.video_handle is None and self.try_reconnect(launching=True):
                return self.state()

            exe = resolve_mpv_exe(self.mpv_exe)
            pipe = self._new_pipe_name()
            args = self._build_args(exe, pipe)

            creationflags = 0
            if IS_WINDOWS:
                creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
                    subprocess, "CREATE_NO_WINDOW", 0
                )
            try:
                process = subprocess.Popen(
                    args,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creationflags,
                )
            except OSError as exc:
                raise PlayerError(tr("Не удалось запустить mpv: {}").format(exc)) from exc

            # Save the address before waiting for IPC so a later launch
            # can reconnect even if the app closes during startup.
            self._write_player_json(pipe, process.pid)
            ipc = MpvIpc(pipe, name="mpv")
            try:
                ipc.connect(timeout=12.0)
                self._send_language(ipc)
                # Wait for a responsive IPC channel before returning state.
                initial = self._query_state(ipc)
            except PlayerError as exc:
                ipc.close()
                self._remove_player_json(pipe)
                try:
                    process.terminate()
                except OSError:
                    pass
                raise PlayerError(tr("mpv запущен, но IPC недоступен: {}").format(exc)) from exc

            initial["embedded"] = self.video_handle is not None
            self._process = process
            self._ipc = ipc
            self._pipe_path = pipe
            self._expected_exit = False
            self._mpv_pid = process.pid
            self._generation += 1
            gen = self._generation
            self._store_state(initial)
            monitor = threading.Thread(
                target=self._monitor_loop, args=(ipc, gen), name="mpv-monitor", daemon=True
            )
            self._monitor = monitor
            self._log(f"launched mpv pid={process.pid}")
            monitor.start()
            return self.state()

    # Monitoring and state

    def _store_state(self, state: dict[str, Any]) -> None:
        with self._state_lock:
            self._state = state
            self._state_revision += 1

    def _query_state(self, ipc: MpvIpc) -> PlayerState:
        return read_snapshot(
            ipc,
            embedded=self.video_handle is not None and self._process is not None,
            process_id=self._mpv_pid,
            level_label=LEVEL_LABEL,
            night_label=self.settings.get("comfort", {}).get("night_filter_label") or "night_mode",
        )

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
                    reason = f"query error {failures}: {type(exc).__name__}"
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
                    # A command may have published a newer snapshot during polling.
                    if self._state_revision == revision and self._generation == generation:
                        self._state = state
                        self._state_revision += 1
                self._closed.wait(0.25)
            if reason == "loop finished":
                reason = "ipc closed"
        finally:
            if not self._closed.is_set() and self._generation == generation and not self._expected_exit:
                self._log(f"mpv monitor finished: {reason}")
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
        # Long IPC operations hold the lock. The GUI can display the
        # last complete snapshot while connect, loadfile or quit finishes.
        if not self._lock.acquire(blocking=False):
            with self._state_lock:
                return copy.deepcopy(self._state)
        try:
            with self._state_lock:
                snapshot = copy.deepcopy(self._state)
            process = self._process
            if process is not None and process.poll() is not None and self._ipc is not None:
                # The process exited before the monitor cleaned up.
                ipc = self._ipc
                self._disconnect_locked(ipc)
                return default_state()
            if self._ipc is None:
                snapshot["running"] = False
                snapshot["connected"] = False
            return snapshot
        finally:
            self._lock.release()

    # Playback controls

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
                    if not last_state.get("idle") and os.path.normcase(
                        os.path.normpath(last_state.get("path") or "")
                    ) == os.path.normcase(os.path.normpath(path)):
                        if last_state.get("duration") or ipc.get_property("file-format"):
                            loaded = True
                            break
                    time.sleep(0.08)
                if not loaded:
                    raise PlayerError(tr("mpv не открыл файл вовремя"))

                target = max(0.0, number(position))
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
                raise PlayerError(tr("Ошибка управления mpv: {}").format(exc)) from exc

    def command(
        self, action: str, params: dict[str, Any] | None = None, *, expected_path: str | None = None
    ) -> dict[str, Any]:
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
                raise PlayerError(tr("Команда «{}» не выполнена: {}").format(action, exc)) from exc

    def set_media_title(self, expected_path: str, title: str) -> bool:
        """Override the window and media title for this file only. mpv resets file-local options on the next load."""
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

    def clear_osd(self) -> bool:
        """Clear any lingering on-screen message in the attached player."""
        with self._lock:
            ipc = self._ipc
            if ipc is None or ipc.closed.is_set():
                return False
            try:
                ipc.command(["show-text", "", "0"], timeout=1.0)
                return True
            except PlayerError:
                return False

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
                    # The pipe can close before mpv saves state and exits.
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
            # Wait for the running command off the UI thread.
            # A launch in progress may still assign _process. Keep the cleanup
            # thread alive until it can stop the child under the same lock.
            threading.Thread(target=self._detach, name="mpv-detach", daemon=self.video_handle is None).start()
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
                # Disconnect IPC and leave mpv running. Keep player.json
                # so the next launch can reconnect.
                ipc.close()
            self._ipc = None
            self._before_boost = None
            self._process = None
            self._pipe_path = None
            self._generation += 1
            self._store_state(default_state())
