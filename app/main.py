#!/usr/bin/env python3
"""Нативный центр управления better-mpv: PySide6 + Qt Quick (QML).

Запускается по F9 из mpv (через pythonw из .venv проекта) или вручную:
    .venv\\Scripts\\pythonw.exe mpv\\gui\\main.py
"""
from __future__ import annotations

import argparse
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
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtNetwork import QLocalServer, QLocalSocket  # noqa: E402
from PySide6.QtQml import QQmlApplicationEngine  # noqa: E402
from PySide6.QtQuick import QQuickWindow  # noqa: E402
from PySide6.QtQuickControls2 import QQuickStyle  # noqa: E402

from bridge import ControlBridge  # noqa: E402

SERVER_NAME = "better_mpv_control_center_native_v1"
QML_DIR = HERE / "qml"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="better-mpv native control center")
    parser.add_argument("--config-dir", default=None, help="папка конфигурации mpv (по умолчанию %%APPDATA%%\\mpv)")
    parser.add_argument("--state-dir", default=None, help="папка состояния mpv (по умолчанию %%LOCALAPPDATA%%\\mpv)")
    parser.add_argument("--mpv-exe", default=None, help="путь к mpv.exe")
    parser.add_argument("--mpv-arg", action="append", default=[], help="дополнительный аргумент запуска mpv (можно несколько)")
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
    except Exception:  # noqa: BLE001
        pass
    socket.disconnectFromServer()
    return True


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    # Все элементы управления стилизуются вручную, поэтому нужен стиль Basic,
    # а не нативный Windows-стиль (он запрещает кастомизацию background/handle).
    QQuickStyle.setStyle("Basic")
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    try:
        QLocale.setDefault(QLocale(QLocale.Language.Russian, QLocale.Country.Russia))
    except Exception:  # noqa: BLE001
        pass

    app = QGuiApplication(sys.argv[:1])
    app.setApplicationName("better-mpv")
    app.setOrganizationName("better-mpv")
    app.setApplicationDisplayName("better-mpv — центр управления")

    # Резервируем имя до чтения файлов и создания окна. На Windows два
    # процесса могут одновременно начать слушать один и тот же named pipe.
    local_server = QLocalServer(app)
    startup = QLockFile(QDir.temp().filePath(SERVER_NAME + ".lock"))
    locked = startup.tryLock(1500)
    try:
        if activate_existing():
            return 0
        if not locked and startup.error() == QLockFile.LockError.LockFailedError:
            return 1
        QLocalServer.removeServer(SERVER_NAME)
        local_server.listen(SERVER_NAME)
    finally:
        if locked:
            startup.unlock()

    if os.path.isdir(QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        translator = QTranslator(app)
        if translator.load("qtbase_ru", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
            app.installTranslator(translator)

    bridge = ControlBridge(
        config_dir=args.config_dir,
        state_dir=args.state_dir,
        mpv_exe=args.mpv_exe,
        extra_args=args.mpv_arg,
    )
    bridge.enable_async_commands()
    bridge.enable_async_scans()
    bridge.initialize()
    bridge.logger.info("native control center starting (config=%s, state=%s)",
                       bridge.settings["config_dir"], bridge.settings["state_dir"])

    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("app", bridge)

    def on_warnings(warnings) -> None:
        for warning in warnings or []:
            try:
                bridge.logger.warning("QML: %s", warning.toString())
            except Exception:  # noqa: BLE001
                pass

    try:
        engine.warnings.connect(on_warnings)
    except Exception:  # noqa: BLE001
        pass

    main_qml = QML_DIR / "Main.qml"
    engine.load(QUrl.fromLocalFile(str(main_qml)))
    roots = engine.rootObjects()
    if not roots:
        bridge.logger.error("failed to load %s", main_qml)
        bridge.shutdown()
        return 1
    window = roots[0]
    if isinstance(window, QQuickWindow):
        bridge.logger.info("QML window created: %sx%s", window.width(), window.height())

    # Локальный сервер для повторного F9.
    if local_server.isListening():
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
            except Exception:  # noqa: BLE001
                pass

        local_server.newConnection.connect(on_new_connection)
        if local_server.hasPendingConnections():
            QTimer.singleShot(0, on_new_connection)
    else:
        bridge.logger.warning("cannot listen on local server %s: %s", SERVER_NAME, local_server.errorString())

    started = time.time()

    def on_about_to_quit() -> None:
        try:
            bridge.logger.info("native control center stopped (uptime %.1fs)", time.time() - started)
            bridge.shutdown()
        except Exception:  # noqa: BLE001
            pass

    app.aboutToQuit.connect(on_about_to_quit)
    code = app.exec()
    try:
        local_server.close()
    except Exception:  # noqa: BLE001
        pass
    return int(code)


if __name__ == "__main__":
    sys.exit(main())
