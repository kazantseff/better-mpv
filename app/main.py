#!/usr/bin/env python3
"""Нативный центр управления better-mpv: PySide6 + Qt Quick (QML).

Запускается по F9 из mpv (через pythonw из .venv проекта) или вручную:
    .venv\\Scripts\\pythonw.exe mpv\\gui\\main.py
"""
from __future__ import annotations

import argparse
import ctypes
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

# До создания QGuiApplication: единый лёгкий стиль Controls (всё оформление — наше).
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

# QML-плагины Qt Quick ищут зависимые DLL (Qt6Quick.dll и др.) через PATH.
# PySide6 добавляет свои каталоги в DLL search path, но для плагинов этого мало,
# поэтому явно добавляем каталог PySide6 в PATH и add_dll_directory.
import PySide6 as _PySide6  # noqa: E402

_PYSIDE_DIR = Path(_PySide6.__file__).resolve().parent
os.environ["PATH"] = str(_PYSIDE_DIR) + os.pathsep + os.environ.get("PATH", "")
try:
    os.add_dll_directory(str(_PYSIDE_DIR))
except (AttributeError, OSError):
    pass

from PySide6.QtCore import QDir, QLockFile, QLibraryInfo, QLocale, QTimer, QTranslator, QUrl, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication, QIcon  # noqa: E402
from PySide6.QtNetwork import QLocalServer, QLocalSocket  # noqa: E402
from PySide6.QtQml import QQmlApplicationEngine  # noqa: E402
from PySide6.QtQuick import QQuickWindow  # noqa: E402
from PySide6.QtQuickControls2 import QQuickStyle  # noqa: E402

import i18n
from i18n import tr
from config import default_state_dir
from bridge import ControlBridge  # noqa: E402
from player import EXTERNAL_IPC_PIPE  # noqa: E402

SERVER_NAME = "better_mpv_control_center_native_v1"
QML_DIR = HERE / "qml"
ASSETS_DIR = HERE / "assets"
ICON_PATH = ASSETS_DIR / "better-mpv.ico"
APP_NAME = "BetterMPV"
APP_DISPLAY_NAME = "BetterMPV — Центр управления"
APP_USER_MODEL_ID = "BetterMPV.Center"


def _set_windows_app_user_model_id() -> None:
    """Отдельная группа на панели задач и собственное имя/иконка для окна."""
    if os.name != "nt":
        return
    try:
        shell32 = ctypes.windll.shell32
        shell32.SetCurrentProcessExplicitAppUserModelID.argtypes = [ctypes.c_wchar_p]
        shell32.SetCurrentProcessExplicitAppUserModelID.restype = ctypes.c_long
        shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except (AttributeError, OSError, RuntimeError, TypeError):
        pass


def load_window_icon() -> QIcon:
    """Иконка приложения из assets (многоразмерный .ico, резервно PNG)."""
    if ICON_PATH.is_file():
        icon = QIcon(str(ICON_PATH))
        if not icon.isNull():
            return icon
    return QIcon(str(ASSETS_DIR / "better-mpv-256.png"))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=tr("BetterMPV — центр управления"))
    parser.add_argument("--config-dir", default=None, help=tr("папка конфигурации mpv (по умолчанию %%APPDATA%%\\mpv)"))
    parser.add_argument("--state-dir", default=None, help=tr("папка состояния mpv (по умолчанию %%LOCALAPPDATA%%\\mpv)"))
    parser.add_argument("--mpv-exe", default=None, help=tr("путь к mpv.exe"))
    parser.add_argument("--mpv-arg", action="append", default=[], help=tr("дополнительный аргумент запуска mpv (можно несколько)"))
    return parser.parse_args(argv)


def activate_existing() -> bool:
    socket = QLocalSocket()
    socket.connectToServer(SERVER_NAME)
    if not socket.waitForConnected(350):
        return False
    try:
        socket.write(b"activate\n")
        socket.flush()
        socket.waitForBytesWritten(350)
    except (AttributeError, OSError, RuntimeError, TypeError):
        pass
    socket.disconnectFromServer()
    return True


def activate_existing_for(timeout_s: float = 3.0) -> bool:
    """Несколько попыток активации: главный экземпляр мог ещё не успеть
    поднять QLocalServer, пока сам запускается."""
    deadline = time.monotonic() + max(0.0, timeout_s)
    while True:
        if activate_existing():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.08)


class InstanceGuard:
    """Право открыть окно центра есть только у одного процесса.

    На Windows используется именованный мьютекс ядра: он живёт всё время
    работы окна и автоматически освобождается при завершении процесса (даже
    аварийном), поэтому зависших lock-файлов не возникает. На остальных ОС —
    QLockFile, удерживаемый до конца работы приложения.
    """

    ERROR_ALREADY_EXISTS = 183

    def __init__(self, name: str):
        self.name = name
        self.primary = False
        self._handle = None
        self._kernel32 = None
        self._lock: QLockFile | None = None

    def acquire(self) -> bool:
        if os.name == "nt":
            try:
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
                kernel32.CreateMutexW.restype = ctypes.c_void_p
                ctypes.set_last_error(0)
                handle = kernel32.CreateMutexW(None, False, "Local\\better_mpv_center_" + self.name)
                err = ctypes.get_last_error()
                if handle:
                    self._kernel32 = kernel32
                    self._handle = handle
                    self.primary = err != self.ERROR_ALREADY_EXISTS
                    return self.primary
            except (AttributeError, OSError, RuntimeError, TypeError):
                pass
        self._lock = QLockFile(QDir.temp().filePath(self.name + ".lock"))
        self.primary = bool(self._lock.tryLock(0))
        return self.primary

    def release(self) -> None:
        if self._handle is not None:
            try:
                self._kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
                self._kernel32.CloseHandle.restype = ctypes.c_bool
                self._kernel32.CloseHandle(self._handle)
            except (AttributeError, OSError, RuntimeError, TypeError):
                pass
            self._handle = None
        if self._lock is not None:
            try:
                if self._lock.isLocked():
                    self._lock.unlock()
            except (AttributeError, OSError, RuntimeError, TypeError):
                pass
            self._lock = None
        self.primary = False


def _run_center(app: QGuiApplication, args: argparse.Namespace, local_server: QLocalServer) -> int:
    if os.path.isdir(QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        translator = QTranslator(app)
        if translator.load("qtbase_ru", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
            app.installTranslator(translator)

    bridge = ControlBridge(
        config_dir=args.config_dir,
        state_dir=args.state_dir,
        mpv_exe=args.mpv_exe,
        extra_args=args.mpv_arg,
        external_pipe=EXTERNAL_IPC_PIPE,
    )
    bridge.enable_async_commands()
    bridge.enable_async_scans()
    bridge.logger.info("native control center starting")

    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("app", bridge)

    def on_warnings(warnings) -> None:
        for warning in warnings or []:
            try:
                bridge.logger.warning("QML warning at line %d, column %d", warning.line(), warning.column())
            except (AttributeError, OSError, RuntimeError, TypeError):
                pass

    try:
        engine.warnings.connect(on_warnings)
        engine.setOutputWarningsToStandardError(False)
    except (AttributeError, OSError, RuntimeError, TypeError):
        pass

    main_qml = QML_DIR / "Main.qml"
    engine.load(QUrl.fromLocalFile(str(main_qml)))
    roots = engine.rootObjects()
    if not roots:
        bridge.logger.error("failed to load Main.qml")
        bridge.shutdown()
        return 1
    window = roots[0]
    if isinstance(window, QQuickWindow):
        try:
            def update_app_name():
                QLocale.setDefault(QLocale(bridge.languageId))
                app.setApplicationDisplayName(tr(APP_DISPLAY_NAME))

            bridge.languageChanged.connect(update_app_name)
            update_app_name()
            icon = load_window_icon()
            if not icon.isNull():
                window.setIcon(icon)
        except (AttributeError, OSError, RuntimeError, TypeError):
            pass
        if sys.platform == "win32" and app.platformName() == "windows":
            from video_host import VideoHost
            video = VideoHost(window)
            bridge.player_manager.video_handle = video.handle
        bridge.logger.info("QML window created: %sx%s", window.width(), window.height())

    bridge.initialize()

    # Локальный сервер для повторного F9: поднимает уже открытое окно.
    def on_new_connection() -> None:
        while local_server.hasPendingConnections():
            conn = local_server.nextPendingConnection()
            # Для активации достаточно самого соединения.
            conn.disconnectFromServer()
            conn.deleteLater()
        try:
            if isinstance(window, QQuickWindow):
                if window.visibility() == QQuickWindow.Visibility.Minimized:
                    window.showNormal()
                window.raise_()
                window.requestActivate()
        except (AttributeError, OSError, RuntimeError, TypeError):
            pass
        QTimer.singleShot(1700, bridge.clearMpvOsd)

    local_server.newConnection.connect(on_new_connection)
    if local_server.hasPendingConnections():
        QTimer.singleShot(0, on_new_connection)
    # Первый запуск тоже мог быть из mpv со старым open_gui.lua (долгое OSD).
    QTimer.singleShot(1700, bridge.clearMpvOsd)

    started = time.time()

    def on_about_to_quit() -> None:
        try:
            bridge.logger.info("native control center stopped (uptime %.1fs)", time.time() - started)
            bridge.shutdown()
        except (AttributeError, OSError, RuntimeError, TypeError):
            pass

    app.aboutToQuit.connect(on_about_to_quit)
    return int(app.exec())


def main(argv: list[str] | None = None) -> int:
    i18n.set_language(i18n.read_preference(default_state_dir() / "control_center"))
    args = parse_args(argv)
    if args.state_dir:
        i18n.set_language(i18n.read_preference(Path(args.state_dir) / "control_center"))
    # F9 and Desktop shortcuts bypass the batch launcher.
    local_mpv = HERE.parent / "mpv.local"
    if not (args.mpv_exe or os.getenv("BETTER_MPV_MPV_EXE") or os.getenv("MPV_EXE")) and local_mpv.is_file():
        with local_mpv.open(encoding="utf-8-sig") as file:
            args.mpv_exe = file.readline().strip() or None
    _set_windows_app_user_model_id()
    # Все элементы управления стилизуются вручную, поэтому нужен стиль Basic,
    # а не нативный Windows-стиль (он запрещает кастомизацию background/handle).
    QQuickStyle.setStyle("Basic")
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    try:
        QLocale.setDefault(QLocale(i18n.language()))
    except (AttributeError, OSError, RuntimeError, TypeError):
        pass

    app = QGuiApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setApplicationDisplayName(tr(APP_DISPLAY_NAME))
    try:
        app.setDesktopFileName(APP_NAME)
    except (AttributeError, OSError, RuntimeError, TypeError):
        pass
    icon = load_window_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)

    # Право открыть окно есть только у одного процесса. Вторичные запуски
    # (сколько бы раз ни нажали F9) никогда не создают окно: они только
    # активируют уже работающий центр.
    guard = InstanceGuard(SERVER_NAME)
    if not guard.acquire():
        guard.release()
        activate_existing_for(3.0)
        return 0

    local_server = QLocalServer(app)
    try:
        # Мы единственный главный процесс и можем безопасно убрать старый
        # named pipe, оставшийся от аварийно завершённого центра.
        QLocalServer.removeServer(SERVER_NAME)
        if not local_server.listen(SERVER_NAME):
            sys.stderr.write(
                f"cannot listen on local server {SERVER_NAME}: {local_server.errorString()}\n"
            )
            return 1
        return _run_center(app, args, local_server)
    finally:
        try:
            local_server.close()
        except (AttributeError, OSError, RuntimeError, TypeError):
            pass
        guard.release()


if __name__ == "__main__":
    sys.exit(main())
