#!/usr/bin/env python3
"""Render FastStack's icon files from the SVG drawings in faststack/icons/.

    python packaging/make_icons.py

To change the icon, replace faststack.svg (48 px and up) and faststack-small.svg
(below 48 px; copy faststack.svg over it if the design is simple enough), run
this, and commit the whole folder. Everything takes the icon from there: the
windows of the running app, the Windows executable, installer and shortcuts, the
macOS bundle and the Linux menu entry.

Needs only what FastStack itself needs (PySide6 and Pillow).
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ICON_DIR = Path(__file__).resolve().parents[1] / "faststack" / "icons"
SMALL_BELOW = 48
# Title bar, taskbar and Alt+Tab at 100% to 400% scaling.
ICO_SIZES = (16, 20, 24, 28, 32, 40, 48, 56, 64, 72, 80, 96, 128, 256)
PNG_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256, 512)


def render(size: int) -> Image.Image:
    name = "faststack-small.svg" if size < SMALL_BELOW else "faststack.svg"
    renderer = QSvgRenderer(str(ICON_DIR / name))
    if not renderer.isValid():
        raise SystemExit(f"{ICON_DIR / name} is missing or not a valid SVG file")
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter)
    painter.end()
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return Image.open(io.BytesIO(data.data())).convert("RGBA")


def main() -> None:
    for size in PNG_SIZES:
        render(size).save(ICON_DIR / f"faststack-{size}.png", optimize=True)

    # Pillow scales the base image for every size that is not supplied, so each
    # one is supplied: the small sizes have a drawing of their own.
    frames = [render(size) for size in ICO_SIZES]
    frames[-1].save(
        ICON_DIR / "faststack.ico",
        sizes=[(size, size) for size in ICO_SIZES],
        append_images=frames[:-1],
        bitmap_format="bmp",  # Not every Windows program reads small PNG frames.
    )
    render(1024).save(
        ICON_DIR / "faststack.icns",
        append_images=[render(size) for size in (32, 64, 128, 256, 512)],
    )
    print(f"Wrote {len(PNG_SIZES)} PNG files, faststack.ico and faststack.icns")


if __name__ == "__main__":
    main()
