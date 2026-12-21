"""Drag a texture in an unwrapped chart without altering model geometry."""

import math

import numpy as np

from PySide6 import QtCore, QtWidgets


class FaceTexturePreview(QtWidgets.QLabel):
    translated = QtCore.Signal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._size_mm = None
        self._last = None
        self.setMouseTracking(True)

    def set_chart(self, pixmap, size_mm):
        self._size_mm = (tuple(size_mm) if len(size_mm) == 2
                         and all(math.isfinite(x) and x > 0. for x in size_mm) else None)
        self.setPixmap(pixmap)
        if self._last is None:
            self.setCursor(QtCore.Qt.OpenHandCursor if self._size_mm else QtCore.Qt.ArrowCursor)

    def clear_chart(self):
        self._size_mm = self._last = None
        self.setCursor(QtCore.Qt.ArrowCursor)
        super().clear()

    def _chart_rect(self):
        if self._size_mm is None or self.pixmap().isNull():
            return QtCore.QRectF()
        size = self.pixmap().deviceIndependentSize()
        area = QtCore.QRectF(self.contentsRect())
        return QtCore.QRectF(area.center() - QtCore.QPointF(size.width() / 2, size.height() / 2), size)

    def mousePressEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and self._chart_rect().contains(event.position()):
            self._last = event.position()
            self.setCursor(QtCore.Qt.ClosedHandCursor)
            event.accept()
        else:
            super().mousePressEvent(event)

    def _drag(self, position):
        if self._last is None:
            return False
        rectangle = self._chart_rect()
        if not rectangle.isValid():
            self._last = None
            return False
        delta = position - self._last
        self._last = position
        if not delta.isNull():
            self.translated.emit(delta.x() * self._size_mm[0] / rectangle.width(),
                                 -delta.y() * self._size_mm[1] / rectangle.height())
        return True

    def mouseMoveEvent(self, event):
        if self._drag(event.position()):
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and self._drag(event.position()):
            self._last = None
            self.setCursor(QtCore.Qt.OpenHandCursor)
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def hideEvent(self, event):
        self._last = None
        self.setCursor(QtCore.Qt.OpenHandCursor if self._size_mm else QtCore.Qt.ArrowCursor)
        super().hideEvent(event)


def texture_editor_title(chart, *, image):
    mapping = getattr(chart, 'mapping', None)
    if image:
        return {'cylinder': 'Cylindrical Image Texture', 'cone': 'Conical Image Texture',
                'sphere': 'Spherical Image Texture', 'torus': 'Toroidal Image Texture'}.get(mapping, 'Planar Image Texture')
    return {'cylinder': 'Cylindrical Face Pattern', 'cone': 'Conical Face Pattern',
            'sphere': 'Spherical Face Pattern', 'torus': 'Toroidal Face Pattern'}.get(mapping, 'Face Pattern')


def chart_note(chart, translate):
    mapping = getattr(chart, 'mapping', None)
    label = {'cone': 'Flat development of the conical side.',
             'sphere': 'Width is measured at the equator; images narrow toward the poles.',
             'torus': 'Width is measured on the outside; the inner wall compresses the texture.'}.get(mapping)
    return '\n' + translate(label) if label else ''


def mask_outside_chart(image, x, y, chart, color):
    contains = getattr(chart, 'contains_chart_points', None)
    if contains is None:
        return image
    domain = contains(np.asarray(x)[None, :], np.asarray(y)[:, None])
    background = (color.red(), color.green(), color.blue()) if image.ndim == 3 else color.value()
    result = image.copy()
    result[~domain] = background
    return result
