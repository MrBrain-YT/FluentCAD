"""Own ordinary viewport clicks only while a crossing edge pick is armed."""
from PySide6 import QtCore, QtWidgets

from UI.main.bezier_z_drag import camera_pose


class FormCrossEdgePicker(QtCore.QObject):
    def __init__(self, view, navigation, armed, select):
        super().__init__(view)
        self.view = view
        self.navigation = navigation
        self.armed = armed
        self.select = select
        self.press = None
        self.owns_release = False
        view.installEventFilter(self)

    def interrupt(self):
        self.press = None

    def close(self):
        if self.view is not None:
            self.view.removeEventFilter(self)
        self.view = None
        self.press = None
        self.owns_release = False
        self.deleteLater()

    def eventFilter(self, watched, event):
        if self.view is None or watched is not self.view:
            return False
        kind = event.type()
        events = QtCore.QEvent.Type
        left = QtCore.Qt.LeftButton
        plain = QtCore.Qt.NoModifier
        if kind in (events.Hide, events.Resize, events.Leave, events.UngrabMouse, events.Wheel):
            self.interrupt()
            return False
        if kind in (events.MouseButtonPress, events.MouseButtonDblClick):
            self.interrupt()
            if event.button() != left:
                return False
            self.owns_release = False
            if (not self.armed() or event.modifiers() != plain or event.buttons() != left
                    or getattr(self.navigation, 'mode', None) is not None
                    or not self.view.rect().contains(event.position().toPoint())):
                return False
            reserves = getattr(self.navigation, 'reserves_mouse_press', None)
            if callable(reserves) and reserves(event):
                return False
            self.press = (event.position(), camera_pose(self.view))
            self.owns_release = True
            return True
        if kind == events.MouseMove and self.owns_release:
            if self.press and ((event.position() - self.press[0]).manhattanLength()
                               >= QtWidgets.QApplication.startDragDistance()):
                self.interrupt()
            return True
        if kind == events.MouseButtonRelease and event.button() == left and self.owns_release:
            self.owns_release = False
            press, self.press = self.press, None
            if (press is not None and self.armed() and event.modifiers() == plain
                    and getattr(self.navigation, 'mode', None) is None
                    and (event.position() - press[0]).manhattanLength() < QtWidgets.QApplication.startDragDistance()
                    and camera_pose(self.view) == press[1]):
                self.select(event.position())
            return True
        return False
