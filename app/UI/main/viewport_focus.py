"""Focus the native CAD pane before Qt forwards the original input event."""
from PySide6 import QtCore


def logical_pane_rect(bounds, size):
    x0, y0, x1, y1 = bounds
    width, height = size.width(), size.height()
    left, right = round(x0 * width), round(x1 * width)
    top, bottom = round((1. - y1) * height), round((1. - y0) * height)
    return QtCore.QRect(left, top, right - left, bottom - top)


class ViewportFocus(QtCore.QObject):
    def __init__(self, widget, scene, can_switch):
        super().__init__(widget)
        self.widget, self.scene, self.can_switch = widget, scene, can_switch
        widget.installEventFilter(self)

    def viewport_rect(self):
        return logical_pane_rect(self.scene.primary.GetViewport(), self.widget.size())

    def eventFilter(self, watched, event):
        if watched is not getattr(self, 'widget', None) or self.scene.layout != 'quad':
            return False
        kind = event.type()
        if kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick,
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
        return False
