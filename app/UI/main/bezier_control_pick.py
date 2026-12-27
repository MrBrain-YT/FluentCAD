"""Pick displayed Form cage points without changing VTK's active pick mode."""

from math import hypot

from PySide6 import QtCore, QtWidgets

from UI.main.bezier_z_drag import camera_pose, project


def visible_control_pole(view, position, points, normal=(0., 0., 1.), *, require_unique=False):
    """Choose the closest displayed point, favoring the front at equal distance.

    The cage is an editing overlay: intentionally use its displayed points, not
    a surface actor, which could otherwise hide off-surface control poles.
    For a strictly isolated edit, refuse near-tied screen hits rather than
    guessing which of the overlapping poles the user intended.
    """
    if not view.rect().contains(position.toPoint()):
        return None
    hits = []
    for index, point in enumerate(points):
        screen = project(view, point)
        if screen is None:
            continue
        x, y, depth = screen
        if not (0. <= x < view.width() and 0. <= y < view.height()):
            continue
        distance = hypot(x - position.x(), y - position.y())
        if distance <= 8.:
            hits.append((distance, depth, index))
    if not hits:
        return None
    closest = min(hit[0] for hit in hits)
    nearby = [hit for hit in hits if hit[0] <= closest + .75]
    if require_unique and len(nearby) != 1:
        return None
    return min(nearby, key=lambda hit: (hit[1], hit[0], hit[2]))[2]


class BezierControlPick(QtCore.QObject):
    """Observe normal clicks and own only an accepted modifier-left drag."""

    def __init__(self, view, navigation, on_click, begin_drag, move_drag, cancel_drag, *,
                 on_double_click=None, drag_modifier=QtCore.Qt.ShiftModifier,
                 alternate_drag_modifier=None, alternate_begin_drag=None, on_finish_drag=None):
        super().__init__(view)
        self.view = view
        self.navigation = navigation
        self.on_click = on_click
        self.begin_drag = begin_drag
        self.move_drag = move_drag
        self.cancel_drag = cancel_drag
        self.on_finish_drag = on_finish_drag
        self.on_double_click = on_double_click
        self.drag_modifier = drag_modifier
        self.alternate_drag_modifier = alternate_drag_modifier
        self.alternate_begin_drag = alternate_begin_drag
        self.active_modifier = drag_modifier
        self.press = self.drag = None
        self.swallow_release = False
        self.window = view.window()
        view.installEventFilter(self)
        if self.window is not view:
            self.window.installEventFilter(self)

    def _end_drag(self, restore):
        state, self.drag = self.drag, None
        if state is not None:
            if restore:
                self.cancel_drag(state)
            elif self.on_finish_drag is not None:
                self.on_finish_drag(state)

    def interrupt(self):
        self.press = None
        self._end_drag(restore=True)

    def close(self):
        if self.view is None:
            return
        self.view.removeEventFilter(self)
        if self.window is not self.view:
            self.window.removeEventFilter(self)
        self._end_drag(restore=True)
        self.press = self.view = self.window = None
        self.deleteLater()

    def eventFilter(self, watched, event):
        kind = event.type()
        et = QtCore.QEvent.Type
        left = QtCore.Qt.LeftButton
        plain = QtCore.Qt.NoModifier
        modifier_key = QtCore.Qt.Key_Alt if self.active_modifier == QtCore.Qt.AltModifier else QtCore.Qt.Key_Shift
        navigating = getattr(self.navigation, 'mode', None) is not None
        if kind in (et.WindowDeactivate, et.Hide):
            self.press = None
            self._end_drag(restore=True)
        if watched is not self.view:
            return False
        if self.drag is not None:
            if kind in (et.ShortcutOverride, et.KeyPress) and event.key() == QtCore.Qt.Key_Escape:
                if kind == et.KeyPress:
                    self._end_drag(restore=True)
                event.accept()
                return True
            interrupted = (kind in (et.Resize, et.Leave, et.UngrabMouse, et.Wheel,
                                    et.MouseButtonPress, et.MouseButtonDblClick)
                           or kind == et.KeyRelease and event.key() == modifier_key
                           or navigating or camera_pose(self.view) != self.drag[0].pose)
            if interrupted:
                self._end_drag(restore=True)
            elif kind in (et.MouseMove, et.MouseButtonRelease):
                inside = self.view.rect().contains(event.position().toPoint())
                if not inside or event.modifiers() != self.active_modifier:
                    self._end_drag(restore=True)
                elif ((kind == et.MouseMove and event.buttons() == left)
                      or (kind == et.MouseButtonRelease and event.button() == left)):
                    self.move_drag(self.drag, event.position())
                    if kind == et.MouseButtonRelease:
                        self._end_drag(restore=False)
                else:
                    self._end_drag(restore=True)
                if kind == et.MouseButtonRelease and event.button() == left:
                    self.swallow_release = False
                return True
        if kind == et.MouseButtonRelease and event.button() == left and self.swallow_release:
            self.swallow_release = False
            return True
        if kind == et.MouseButtonPress:
            self.press = None
            if event.button() == left:
                self.swallow_release = False
            reserved = getattr(self.navigation, 'reserves_mouse_press', None)
            if callable(reserved) and reserved(event) is True:
                return False
            if not navigating and event.button() == left and event.buttons() == left:
                if event.modifiers() == plain:
                    self.press = (event.position(), camera_pose(self.view))
                elif event.modifiers() == self.drag_modifier or (
                        self.alternate_begin_drag is not None and event.modifiers() == self.alternate_drag_modifier):
                    self.active_modifier = event.modifiers()
                    begin = self.begin_drag if self.active_modifier == self.drag_modifier else self.alternate_begin_drag
                    self.drag = begin(event.position())
                    if self.drag is not None:
                        self.swallow_release = True
                        self.view.setFocus(QtCore.Qt.MouseFocusReason)
                        return True
        elif kind == et.MouseMove and self.press is not None:
            if ((event.position() - self.press[0]).manhattanLength()
                    >= QtWidgets.QApplication.startDragDistance()):
                self.press = None
        elif kind == et.MouseButtonDblClick:
            self.press = None
            if (self.on_double_click is not None and not navigating and event.button() == left
                    and event.buttons() == left and event.modifiers() == plain
                    and self.on_double_click(event.position())):
                event.accept()
                return True
        elif kind == et.MouseButtonRelease:
            press, self.press = self.press, None
            if (press is not None and not navigating and event.button() == left and event.modifiers() == plain
                    and (event.position() - press[0]).manhattanLength() < QtWidgets.QApplication.startDragDistance()
                    and camera_pose(self.view) == press[1]):
                self.on_click(event.position())
        elif kind in (et.Wheel, et.Leave, et.Resize, et.UngrabMouse):
            self.press = None
        return False
