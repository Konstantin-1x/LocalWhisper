import struct
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

svg = QSvgRenderer("assets/icon.svg")
sizes = (16, 24, 32, 48, 64, 128, 256)
header = struct.pack("<HHH", 0, 1, len(sizes))
body = b""
for n in sizes:
    img = QImage(n, n, QImage.Format_ARGB32)
    img.fill(0)
    p = QPainter(img)
    svg.render(p)
    p.end()
    arr = QByteArray()
    buf = QBuffer(arr)
    buf.open(QIODevice.WriteOnly)
    assert img.save(buf, "PNG")
    header += struct.pack(
        "<BBBBHHII", n % 256, n % 256, 0, 0, 1, 32, len(arr), 6 + 16 * len(sizes) + len(body)
    )
    body += bytes(arr)
Path("assets/LocalWhisper.ico").write_bytes(header + body)
