"""Small nonblocking progress ring for the native slicer startup placeholder."""
from PySide6 import QtCore, QtGui, QtWidgets


class SlicerLoadingRing(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(40, 40)
        self.setObjectName('slicerLoadingRing')
        self.clock = QtCore.QElapsedTimer()
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(24)
        self.timer.timeout.connect(self.update)

    def showEvent(self, event):
        super().showEvent(event)
        self.clock.start()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def paintEvent(self, _event):
        elapsed = self.clock.elapsed() if self.clock.isValid() else 0
        angle = -round((elapsed % 1200) * 360 / 1200)
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        circle = QtCore.QRectF(5.5, 5.5, 29, 29)
        track = self.palette().color(QtGui.QPalette.Highlight)
        track.setAlpha(48)
        painter.setPen(QtGui.QPen(track, 2.5))
        painter.drawEllipse(circle)
        painter.setPen(QtGui.QPen(self.palette().color(QtGui.QPalette.Highlight), 3,
                                  QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
        painter.drawArc(circle, angle * 16, -100 * 16)
        painter.end()
