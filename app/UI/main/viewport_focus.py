"""Focus the native CAD pane before Qt forwards the original input event."""
from PySide6 import QtCore, QtGui, QtWidgets

from UI.model.viewport_layout import viewport_panes


def logical_pane_rect(bounds, size):
    x0, y0, x1, y1 = bounds
    width, height = size.width(), size.height()
    left, right = round(x0 * width), round(x1 * width)
    top, bottom = round((1. - y1) * height), round((1. - y0) * height)
    return QtCore.QRect(left, top, right - left, bottom - top)


class PaneFrame(QtWidgets.QWidget):
    def __init__(self, parent, scene):
        super().__init__(parent)
        self.scene = scene
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setAttribute(QtCore.Qt.WA_NoSystemBackground)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.hide()

    def refresh(self):
        self.setVisible(self.scene.layout == 'quad')
        if self.scene.layout == 'quad':
            self.setGeometry(self.parentWidget().rect())
            self.raise_()
            self.update()

    def paintEvent(self, _event):
        if self.scene.layout != 'quad':
            return
        painter = QtGui.QPainter(self)
        for index, pane in enumerate(viewport_panes('quad'), 1):
            rect = logical_pane_rect(pane.bounds, self.size())
            active = pane.key == self.scene.active
            painter.setPen(QtGui.QPen(QtGui.QColor('#66b8f5' if active else '#6d7782'), 2 if active else 1))
            painter.drawRect(rect.adjusted(1, 1, -2, -2))
            tag = QtCore.QRect(rect.x() + 8, rect.y() + rect.height() - 29, 22, 19)
            painter.fillRect(tag, QtGui.QColor(27, 38, 51, 185))
            painter.setPen(QtGui.QColor('#eaf3fb'))
            painter.drawText(tag, QtCore.Qt.AlignCenter, str(index))


class ViewportFocus(QtCore.QObject):
    def __init__(self, widget, scene, can_switch):
        super().__init__(widget)
        self.widget, self.scene, self.can_switch = widget, scene, can_switch
        self.frame = PaneFrame(widget, scene)
        widget.installEventFilter(self)

    def viewport_rect(self):
        return logical_pane_rect(self.scene.primary.GetViewport(), self.widget.size())

    def refresh(self):
        self.frame.refresh()

    def eventFilter(self, watched, event):
        if watched is not getattr(self, 'widget', None) or self.scene.layout != 'quad':
            return False
        kind = event.type()
        if kind in (QtCore.QEvent.Show, QtCore.QEvent.Resize):
            self.refresh()
        elif kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick,
                      QtCore.QEvent.Wheel, QtCore.QEvent.NativeGesture):
            if kind in (QtCore.QEvent.Wheel, QtCore.QEvent.NativeGesture) and getattr(
                    event, 'buttons', lambda: QtCore.Qt.NoButton)() != QtCore.Qt.NoButton:
                return False
            point = event.position()
            logical = self.widget.width(), self.widget.height()
            pane = self.scene.pane_for((point.x(), point.y()), logical)
            if pane is not None and pane.key != self.scene.active:
                if not self.can_switch():
                    return True
                self.scene.activate(pane.key)
                self.refresh()
        return False
