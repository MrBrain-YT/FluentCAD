"""Render FluentCAD's vector mark for its native windows and release builds."""
from pathlib import Path

from PySide6 import QtCore, QtGui, QtSvg


ICON_FILE = Path(__file__).resolve().parents[1] / 'images' / 'fluentcad.svg'
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def render_app_icon(size):
    renderer = QtSvg.QSvgRenderer(str(ICON_FILE))
    if not renderer.isValid():
        raise RuntimeError(f'Cannot load the FluentCAD icon: {ICON_FILE}')
    image = QtGui.QImage(size, size, QtGui.QImage.Format.Format_RGBA8888)
    image.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(image)
    try:
        renderer.render(painter)
    finally:
        painter.end()
    return image


def application_icon():
    icon = QtGui.QIcon()
    for size in ICON_SIZES:
        icon.addPixmap(QtGui.QPixmap.fromImage(render_app_icon(size)))
    return icon
