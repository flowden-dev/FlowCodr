"""Render app.png and the multi-size app.ico from the SVG sources in resources."""

import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

RESOURCES = Path(__file__).resolve().parents[1] / "src/flowcodr/resources"
SMALL = (16, 20, 24, 32)
LARGE = (40, 48, 64, 128, 256)


def draw(source: Path, size: int) -> QImage:
    renderer = QSvgRenderer(QByteArray(source.read_bytes()))
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    return image.convertToFormat(QImage.Format.Format_ARGB32)


def png(image: QImage) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


def bitmap(image: QImage) -> bytes:
    """The plain form of an icon. Parts of Windows only read PNG for the size of 256."""
    size = image.width()
    pixels, masks = b"", b""
    for y in range(size - 1, -1, -1):
        row = bytes(image.constScanLine(y))
        pixels += row
        bits = "".join("0" if alpha else "1" for alpha in row[3::4]).ljust(
            (size + 31) // 32 * 32, "0"
        )
        masks += int(bits, 2).to_bytes(len(bits) // 8, "big")
    header = struct.pack(
        "<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, len(pixels + masks), 0, 0, 0, 0
    )
    return header + pixels + masks


def main() -> int:
    QGuiApplication(sys.argv[:1])
    images = [(s, draw(RESOURCES / "app-small.svg", s)) for s in SMALL]
    images += [(s, draw(RESOURCES / "app.svg", s)) for s in LARGE]
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = len(header) + 16 * len(images)
    entries, payload = b"", b""
    for size, image in images:
        side = 0 if size >= 256 else size
        data = bitmap(image) if side else png(image)
        entries += struct.pack("<BBBBHHII", side, side, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
        payload += data
    (RESOURCES / "app.ico").write_bytes(header + entries + payload)
    (RESOURCES / "app.png").write_bytes(png(draw(RESOURCES / "app.svg", 256)))
    print("Rendered app.ico and app.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
