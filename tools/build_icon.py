"""Rebuild the Windows multi-resolution icon from the sidebar mark."""
from pathlib import Path
import struct

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

assets = Path(__file__).resolve().parents[1] / "app" / "assets"
renderer = QSvgRenderer(str(assets / "mark.svg"))
assert renderer.isValid()
image = QImage(1024, 1024, QImage.Format_ARGB32_Premultiplied)
image.fill(Qt.transparent)
painter = QPainter(image)
renderer.render(painter)
painter.end()
sizes = [16, 24, 32, 48, 64, 128, 256]
header = bytearray(struct.pack("<HHH", 0, 1, len(sizes)))
payload = bytearray()
for size in sizes:
    frame = image.scaled(size, size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    if not frame.save(buffer, "PNG"):
        raise RuntimeError("Cannot encode icon")
    png = bytes(buffer.data())
    header.extend(struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32,
                              len(png), 6 + 16 * len(sizes) + len(payload)))
    payload.extend(png)
    if size == 256:
        (assets / "better-mpv-256.png").write_bytes(png)
(assets / "better-mpv.ico").write_bytes(header + payload)
