"""Route an ordinary Line click or a held-pointer tangent-arc drag."""
from PySide6 import QtCore

from UI.model.tools.Line import Line


class SketchLineGesture(QtCore.QObject):
    def __init__(self, view, manager, display_point, *, navigation_press=lambda _event: False):
        super().__init__(view)
        self.view, self.manager, self.display_point = view, manager, display_point
        self.navigation_press = navigation_press
        self.tool = None
        view.installEventFilter(self)

    def cancel(self):
        # Keep the owned release until it arrives, even after Escape. Do not
        # pass that release to a newly active drawing or selection tool.
        return self.tool is not None and self.tool.cancel_arc_drag()

    def eventFilter(self, watched, event):
        if watched is not self.view:
            return False
        kind = event.type()
        if kind in (QtCore.QEvent.Hide, QtCore.QEvent.WindowDeactivate, QtCore.QEvent.UngrabMouse):
            self.cancel()
            self.tool = None
            return False
        manager = self.manager
        pressed = (kind in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonDblClick)
                   and event.button() == QtCore.Qt.LeftButton)
        released = kind == QtCore.QEvent.MouseButtonRelease and event.button() == QtCore.Qt.LeftButton
        moving = kind == QtCore.QEvent.MouseMove and self.tool is not None
        if not (pressed or released or moving):
            return False

        active = manager.active_tool
        if pressed and self.tool is None and self.navigation_press(event):
            return False
        if pressed:
            if (not isinstance(active, Line) or not active.is_drawing or manager.interaction_locked
                    or not manager.sketch_editing or getattr(manager, 'viewport_navigation_mode', None)):
                return False
            self.tool = active
            self.view.setFocus(QtCore.Qt.MouseFocusReason)
        tool = self.tool
        if tool is None:
            return False
        if released:
            self.tool = None

        # Selection and preview consumers still read this interactor position.
        # This event is consumed before QVTK would update it on its own.
        x, y = self.display_point(event.position())
        cursor = round(x), round(y)
        iren = manager.plotter.iren.interactor
        iren.SetEventPosition(*cursor)
        control = bool(event.modifiers() & QtCore.Qt.ControlModifier)
        iren.SetControlKey(control)
        iren.SetShiftKey(bool(event.modifiers() & QtCore.Qt.ShiftModifier))
        if tool is not active or not tool.is_drawing:
            tool.cancel_arc_drag()
            return True
        if moving and not event.buttons() & QtCore.Qt.LeftButton:
            tool.cancel_arc_drag()
            self.tool = None
            return False
        try:
            position = manager._screen_to_drawing_plane(manager.active_center, manager.active_normal, cursor=cursor)
        except ValueError:
            tool.cancel_arc_drag()
            return True
        pointer = event.position().x(), event.position().y()
        if pressed:
            tool.pointer_press(position, pointer, control)
        elif released:
            tool.pointer_release(position, pointer, control)
        else:
            tool.pointer_move(position, pointer, control)
        return True
