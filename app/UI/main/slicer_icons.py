"""Render upstream slicer artwork without changing the proportions."""

from functools import lru_cache
from pathlib import Path

from PySide6 import QtCore, QtGui, QtSvg, QtWidgets

_MARKS = {
    'orca': 'OrcaSlicer.svg',
    'bambu': 'BambuStudio.svg',
    'anycubic': 'AnycubicSlicer.png',
}
_DIRECTORY = Path(__file__).resolve().parents[1] / 'images' / 'slicer'


def render_slicer_mark(key, size, installed=True):
    """Return a square transparent image with the source artwork contained inside."""
    path = _DIRECTORY / _MARKS[key]
    renderer = QtSvg.QSvgRenderer(str(path)) if path.suffix == '.svg' else None
    if renderer is not None:
        if not renderer.isValid():
            return QtGui.QImage()
        natural = renderer.viewBox().size()
    else:
        source = QtGui.QImage(str(path))
        natural = source.size()
    if natural.isEmpty():
        return QtGui.QImage()

    target = QtGui.QImage(size, size, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
    target.fill(QtCore.Qt.transparent)
    scale = size / max(natural.width(), natural.height())
    width, height = natural.width() * scale, natural.height() * scale
    rect = QtCore.QRectF((size - width) / 2, (size - height) / 2, width, height)
    with QtGui.QPainter(target) as painter:
        painter.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
        if renderer is not None:
            renderer.render(painter, rect)
        else:
            painter.drawImage(rect, source)

    if installed:
        return target
    # Composite the complete image once so overlapping SVG parts have the
    # same opacity as the rest of the artwork. The tool button stays enabled.
    muted = QtGui.QImage(size, size, target.format())
    muted.fill(QtCore.Qt.transparent)
    with QtGui.QPainter(muted) as painter:
        painter.setOpacity(.40)
        painter.drawImage(0, 0, target)
    return muted


@lru_cache(maxsize=12)
def slicer_icon(key, installed=True, executable=''):
    icon = QtGui.QIcon()
    for size in (22, 32, 40, 64, 80):
        mark = render_slicer_mark(key, size, installed)
        if not mark.isNull():
            icon.addPixmap(QtGui.QPixmap.fromImage(mark))
    if icon.isNull() and installed and executable:
        # A damaged/missing bundled asset should not hide a usable slicer.
        icon = QtWidgets.QFileIconProvider().icon(QtCore.QFileInfo(executable))
    return icon
