"""One native mpv child surface for the lifetime of the Qt Quick window."""

import ctypes
import math
from ctypes import wintypes

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QRect, QRectF, Qt, QTimer, Slot
from PySide6.QtGui import QGuiApplication, QRegion, QWheelEvent, QWindow
from PySide6.QtQuick import QQuickWindow

def set_sheet_layer(sheet: QWindow, enabled: bool) -> None:
    # Windows otherwise copies pixels from the viewport's cutout into the newly
    # exposed video during a scroll. Keep a fully opaque backing layer while masked.
    if QGuiApplication.platformName() != "windows":
        return
    user = ctypes.windll.user32
    hwnd = wintypes.HWND(int(sheet.winId()))
    GWL_EXSTYLE, WS_EX_LAYERED, LWA_ALPHA = -20, 0x80000, 2
    style = user.GetWindowLongW(hwnd, GWL_EXSTYLE)
    if enabled:
        user.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED)
        if not user.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA):
            user.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
    else:
        user.SetWindowLongW(hwnd, GWL_EXSTYLE, style & ~WS_EX_LAYERED)
    sheet.requestUpdate()

def surface_rect(bounds: QRectF) -> QRect:
    # Rounding both edges outwards makes a fractional scroll offset resize mpv by one pixel.
    return QRect(bounds.topLeft().toPoint(), bounds.size().toSize())

def overlay_region(rect: QRect, radius: int, scale: float) -> QRegion:
    radius = min(radius, rect.width() // 2, rect.height() // 2)
    if radius <= 0:
        # At fractional DPI, Windows rounds the child origin and its local mask separately.
        return QRegion(rect if scale.is_integer() else rect.adjusted(-1, -1, 1, 1))
    # Sample the arc at pixel centers and mirror it. Qt's polygon conversion
    # rounds opposite edges differently and can leave a square corner visible.
    region = QRegion(rect.adjusted(0, radius, 0, -radius))
    for row in range(radius):
        inset = round(radius - math.sqrt(radius**2 - (radius - row - 0.5)**2))
        for y in (rect.top() + row, rect.bottom() - row):
            region |= QRegion(rect.left() + inset, y, rect.width() - 2 * inset, 1)
    return region

class VideoHost(QObject):
    def __init__(self, window: QQuickWindow):
        super().__init__(window)
        self.window = window
        self._cursor = None
        self._hide = QTimer(self)
        self._hide.setSingleShot(True)
        self._hide.setInterval(2400)
        self._hide.timeout.connect(self._hide_controls)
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
        self._last: tuple[QRect, QRect, tuple[tuple[QRect, int], ...], float] | None = None
        self.viewport = QWindow(window)
        self.sheet = window.property("playerSheet")
        self.sheet.setParent(self.viewport)
        window.installEventFilter(self)
        self.sheet.installEventFilter(self)
        self.sheet.afterRendering.connect(self.sync, Qt.ConnectionType.QueuedConnection)
        window.setProperty("nativeScroll", True)
        window.afterRendering.connect(self.sync, Qt.ConnectionType.QueuedConnection)
        window.property("floatingPlayer").afterRendering.connect(self.sync, Qt.ConnectionType.QueuedConnection)

    def _hide_controls(self):
        if self.window.property("cinema") and not self.window.property("tracksOpen"):
            if QGuiApplication.mouseButtons() & Qt.MouseButton.LeftButton:
                self._hide.start()
                return
            self.window.setProperty("controlsShown", False)

    def eventFilter(self, source, event):
        if source == self.sheet and event.type() == QEvent.Type.MouseButtonPress:
            # A click in the child cannot clear search focus in the main window by itself.
            self.window.property("videoClip").forceActiveFocus()
        if event.type() == QEvent.Type.Wheel:
            overlay = self.window.property("videoOverlay")
            if overlay and overlay.window() == self.sheet:
                point = self.sheet.mapFromGlobal(event.globalPosition())
                if overlay.contains(overlay.mapFromScene(point)):
                    return True
        if source == self.sheet and event.type() == QEvent.Type.Wheel:
            # The main Flickable owns both wheel momentum and the scroll bar.
            point = self.window.mapFromGlobal(event.globalPosition())
            wheel = QWheelEvent(point, event.globalPosition(), event.pixelDelta(), event.angleDelta(), event.buttons(),
                                event.modifiers(), event.phase(), event.inverted(), event.source(),
                                event.pointingDevice())
            wheel.setTimestamp(event.timestamp())
            QCoreApplication.sendEvent(self.window, wheel)
            return True
        if event.type() in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
            if source.property("cinema"):
                cursor_position = event.position().toPoint()
                if self._cursor != cursor_position or event.type() != QEvent.Type.MouseMove:
                    self._cursor = cursor_position
                    source.setProperty("controlsShown", True)
                    self._hide.start()
        return False

    @Slot()
    def sync(self):
        # Runs on the GUI thread after layout/scroll updates. Never call mpv
        # synchronously here: its child window needs this thread to pump events.
        win = self.window
        # A queued frame can arrive after close has destroyed the native windows.
        # Showing the sheet then recreates windows during Qt teardown.
        if not win.isVisible():
            return
        if win.property("cinema") and win.property("controlsShown") and not win.property("tracksOpen"):
            if not self._hide.isActive():
                self._hide.start()
        else:
            self._hide.stop()
            if not win.property("cinema"):
                self._cursor = None
        target = win.property("videoTarget")
        host = target.window() if target else None
        clip = win.property("videoClip")
        overlay = win.property("videoOverlay")
        if host == self.sheet:
            viewport = surface_rect(clip.mapRectToScene(clip.boundingRect()))
            viewport.setWidth(self.sheet.width())
            if self.viewport.geometry() != viewport:
                self.viewport.setGeometry(viewport)
            # Only window-level tools need a viewport cutout. Menus on the
            # scrolling sheet share mpv's coordinates and use the surface mask.
            mask = QRegion()
            if overlay and overlay.window() != self.sheet:
                bounds = overlay.mapRectToScene(overlay.boundingRect()).toAlignedRect()
                mask = QRegion(viewport).subtracted(QRegion(bounds)).translated(-viewport.topLeft())
                overlay = None
            previous_mask = self.viewport.mask()
            if previous_mask.isEmpty() != mask.isEmpty():
                set_sheet_layer(self.sheet, not mask.isEmpty())
            if previous_mask != mask:
                self.viewport.setMask(mask)
            if not self.viewport.isVisible():
                self.viewport.show()
                self.sheet.show()
        elif self.viewport.isVisible():
            self.sheet.hide()
            self.viewport.hide()
        if not host or not host.isVisible() or not target.isVisible():
            self.surface.hide()
            self._last = None
            return
        rect = surface_rect(target.mapRectToScene(target.boundingRect()))
        visible = rect if host == self.sheet else rect.intersected(
            clip.mapRectToScene(clip.boundingRect()).toAlignedRect())
        if visible.isEmpty():
            self.surface.hide()
            self._last = None
            return
        overlays = (overlay, win.property("videoSkip"), win.property("videoBoost"))
        cutouts = tuple((item.mapRectToScene(item.boundingRect()).toRect(), item.property("rounding") or 0)
                        for item in overlays if item)
        # Reparent the existing HWND so mpv keeps its decoder, position and IPC connection.
        if self.surface.parent() != host:
            self.surface.hide()
            self.surface.setParent(host)
            self._last = None
        scale = host.devicePixelRatio()
        geometry = (rect, visible, cutouts, scale)
        if geometry == self._last:
            return
        previous = self._last
        self._last = geometry
        if not previous or previous[0].size() != rect.size():
            self.surface.setGeometry(rect)
        elif previous[0].topLeft() != rect.topLeft():
            self.surface.setPosition(rect.topLeft())
        # Native children ignore Flickable clipping. Crop, never rescale, at
        # the viewport edge and underneath the fullscreen transport controls.
        region = QRegion() if visible == rect and not cutouts else QRegion(visible)
        for cutout, radius in cutouts:
            region = region.subtracted(overlay_region(cutout, radius, scale))
        self.surface.setMask(region.translated(-rect.topLeft()))
        if not previous:
            self.surface.show()
