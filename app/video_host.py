"""One native mpv child surface for the lifetime of the Qt Quick window."""

import ctypes
from ctypes import wintypes

from PySide6.QtCore import QEvent, QObject, QRect, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QRegion, QWindow
from PySide6.QtQuick import QQuickWindow


class VideoHost(QObject):
    def __init__(self, window: QQuickWindow):
        super().__init__(window)
        self.window = window
        self._cursor = None
        self._hide = QTimer(self)
        self._hide.setSingleShot(True)
        self._hide.setInterval(2400)
        self._hide.timeout.connect(self._hide_controls)
        window.installEventFilter(self)
        self.surface = QWindow(window)
        self.surface.setFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.surface.setGeometry(0, 0, 480, 270)
        self.handle = int(self.surface.winId()) & 0xFFFFFFFF
        if not self.handle:
            raise RuntimeError("Cannot create the embedded video surface")
        # Let the Qt Quick item underneath receive mouse gestures and focus.
        enable = ctypes.windll.user32.EnableWindow
        enable.argtypes = [wintypes.HWND, wintypes.BOOL]
        enable.restype = wintypes.BOOL
        enable(self.handle, False)
        self._last: tuple[QRect, QRect, QRect | None, float] | None = None
        window.afterAnimating.connect(self.sync)

    def _hide_controls(self):
        if self.window.property("cinema") and not self.window.property("tracksOpen"):
            if QGuiApplication.mouseButtons() & Qt.MouseButton.LeftButton:
                self._hide.start()
                return
            self.window.setProperty("controlsShown", False)

    def eventFilter(self, source, event):
        if event.type() in (
            QEvent.Type.MouseMove,
            QEvent.Type.MouseButtonPress,
            QEvent.Type.MouseButtonRelease,
        ):
            if source.property("cinema"):
                cursor_position = event.position().toPoint()
                if self._cursor != cursor_position or event.type() != QEvent.Type.MouseMove:
                    self._cursor = cursor_position
                    source.setProperty("controlsShown", True)
                    self._hide.start()
        return False

    def sync(self):
        # Runs on the GUI thread after layout/scroll updates. Never call mpv
        # synchronously here: its child window needs this thread to pump events.
        win = self.window
        if win.property("cinema") and win.property("controlsShown") and not win.property("tracksOpen"):
            if not self._hide.isActive():
                self._hide.start()
        else:
            self._hide.stop()
            if not win.property("cinema"):
                self._cursor = None
        target = win.property("videoTarget")
        if not target or not win.isVisible() or not target.isVisible():
            self.surface.hide()
            self._last = None
            return
        rect = target.mapRectToScene(target.boundingRect()).toAlignedRect()
        clip = win.property("videoClip")
        visible = rect.intersected(clip.mapRectToScene(clip.boundingRect()).toAlignedRect())
        if visible.isEmpty():
            self.surface.hide()
            self._last = None
            return
        overlay = win.property("videoOverlay")
        cutout = overlay.mapRectToScene(overlay.boundingRect()).toAlignedRect() if overlay else None
        geometry = (rect, visible, cutout, win.devicePixelRatio())
        if geometry == self._last:
            return
        self._last = geometry
        if self.surface.geometry() != rect:
            self.surface.setGeometry(rect)
        # Native children ignore Flickable clipping. Crop, never rescale, at
        # the viewport edge and underneath the fullscreen transport controls.
        region = QRegion() if visible == rect else QRegion(visible.translated(-rect.topLeft()))
        if cutout:
            region = QRegion(visible).subtracted(QRegion(cutout)).translated(-rect.topLeft())
        self.surface.setMask(region)
        self.surface.show()
