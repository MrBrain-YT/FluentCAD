"""Qt pointer stroke for a Trim click followed by continuous curve crossings."""
from math import dist

from PySide6 import QtCore


class SketchTrimGesture(QtCore.QObject):
    JITTER = 2.0  # logical pixels around a cut while the pointer is still there

    def __init__(self, view, manager, display_point, *, navigation_press=lambda _event: False):
        super().__init__(view)
        self.view, self.manager, self.display_point = view, manager, display_point
        self.navigation_press = navigation_press
        self.session = None
        self.last = None
        self.guard_radius = 0.
        view.installEventFilter(self)

    def cancel(self):
        # Keep owning the eventual release, even when Escape cancelled the
        # stroke, so it cannot click through into another tool.
        return self.session is not None and self.session.cancel_stroke()

    def _cursor(self, point):
        cursor = self.display_point(point)
        interactor = self.manager.plotter.iren.interactor
        interactor.SetEventPosition(round(cursor[0]), round(cursor[1]))
        return cursor

    def _advance(self, cursor, contact):
        radius = self.JITTER * self.view.devicePixelRatioF()
        # Leave a junction from the cut itself. A one-pixel overshoot and
        # reversal would otherwise cross the surviving neighbour immediately.
        at_end = (contact is not None and dist(contact, cursor) <= radius
                  and self.session.near_trim_endpoint(contact, radius))
        self.last = contact if at_end else cursor
        self.guard_radius = radius if at_end else 0.

    def _sweep(self, point):
        cursor = self._cursor(point)
        if dist(self.last, cursor) <= self.guard_radius:
            return
        self._advance(cursor, self.session.sweep_stroke(self.last, cursor))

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
                    and self.view.rect().contains(event.position().toPoint())
                    and not getattr(manager, 'viewport_navigation_mode', None) and not event.modifiers() & ctrl
                    and active.begin_stroke()):
                self.session = active
                self.view.setFocus(QtCore.Qt.MouseFocusReason)
                cursor = self._cursor(event.position())
                self._advance(cursor, cursor if active.apply() else None)
                return True
        if self.session is None:
            return False
        if kind == QtCore.QEvent.MouseMove:
            if not event.buttons() & QtCore.Qt.LeftButton:
                self.cancel()
                self.session = self.last = None
                return False
            if manager.sketch_modifier is self.session and self.session.stroke_base is not None:
                if event.modifiers() & ctrl:
                    self._advance(self._cursor(event.position()), None)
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
