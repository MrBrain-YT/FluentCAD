"""Qt pointer stroke for consecutive native Trim picks and a single undo."""
from math import ceil

from PySide6 import QtCore


class SketchTrimGesture(QtCore.QObject):
    STEP = 4.0  # logical pixels; smaller than the nominal viewport pick diameter

    def __init__(self, view, manager, display_point, *, navigation_press=lambda _event: False):
        super().__init__(view)
        self.view, self.manager, self.display_point = view, manager, display_point
        self.navigation_press = navigation_press
        self.session = None
        self.last = None
        view.installEventFilter(self)

    def cancel(self):
        # Keep owning the eventual release, even when Escape cancelled the
        # stroke, so it cannot click through into another tool.
        return self.session is not None and self.session.cancel_stroke()

    def _pick(self, point):
        if not self.view.rect().contains(point.toPoint()):
            return
        x, y = self.display_point(point)
        interactor = self.manager.plotter.iren.interactor
        interactor.SetEventPosition(round(x), round(y))
        self.session.apply()  # Re-pick after every successful graph/actor replacement.

    def _sweep(self, point):
        start = self.last
        self.last = point
        if start is None or start == point:
            return
        delta = point - start
        steps = max(1, min(192, ceil(max(abs(delta.x()), abs(delta.y())) / self.STEP)))
        for step in range(1, steps + 1):
            self._pick(start + delta * (step / steps))

    def eventFilter(self, watched, event):
        if watched is not self.view:
            return False
        kind = event.type()
        if kind in (QtCore.QEvent.Hide, QtCore.QEvent.WindowDeactivate, QtCore.QEvent.UngrabMouse):
            self.cancel()
            self.session = self.last = None
            return False
        manager = self.manager
        ctrl = QtCore.Qt.ControlModifier
        if kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick):
            active = manager.sketch_modifier
            if self.session is None and self.navigation_press(event):
                return False
            if (event.button() == QtCore.Qt.LeftButton and getattr(active, 'command', None) == 'trim'
                    and manager.sketch_editing and not manager.interaction_locked
                    and not getattr(manager, 'viewport_navigation_mode', None) and not event.modifiers() & ctrl
                    and active.begin_stroke()):
                self.session, self.last = active, event.position()
                self.view.setFocus(QtCore.Qt.MouseFocusReason)
                self._pick(self.last)
                return True
        if self.session is None:
            return False
        if kind == QtCore.QEvent.MouseMove and event.buttons() & QtCore.Qt.LeftButton:
            if manager.sketch_modifier is self.session and self.session.stroke_base is not None:
                if event.modifiers() & ctrl:
                    self.last = event.position()
                else:
                    self._sweep(event.position())
            return True
        if kind == QtCore.QEvent.MouseButtonRelease and event.button() == QtCore.Qt.LeftButton:
            if manager.sketch_modifier is self.session and self.session.stroke_base is not None:
                if not event.modifiers() & ctrl:
                    self._sweep(event.position())
                self.session.finish_stroke()
            self.session = self.last = None
            return True
        return False
