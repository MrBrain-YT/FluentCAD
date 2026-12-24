"""One screen-visible, signed normal-offset handle for the hosted mesh cut."""
from dataclasses import dataclass

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.bezier_z_drag import BezierZDrag, camera_pose, project
from UI.model.document_mesh_cut import DatumCutFrame


_WORLD_NORMALS = {'XY': (0., 0., 1.), 'XZ': (0., 1., 0.), 'YZ': (1., 0., 0.)}


def mesh_cut_handle_frame(plane, offset, center):
    if isinstance(plane, DatumCutFrame):
        origin, axes = plane.basis()
        normal = axes[:, 2]
    else:
        normal = np.asarray(_WORLD_NORMALS[plane])
        origin = np.zeros(3)
    anchor = center + normal * (offset - float(np.dot(center - origin, normal)))
    return anchor, normal


class _ArrowOverlay(QtWidgets.QWidget):
    def __init__(self, view):
        super().__init__(view)
        self.setAttribute(QtCore.Qt.WA_TransparentForMouseEvents)
        self.setAttribute(QtCore.Qt.WA_NoSystemBackground)
        self.setFocusPolicy(QtCore.Qt.NoFocus)
        self.arrow = None

    def display(self, arrow, active):
        self.arrow = arrow
        self.active = active
        self.setVisible(arrow is not None)
        if arrow is not None:
            self.raise_()
            self.update()

    def paintEvent(self, _event):
        if self.arrow is None:
            return
        start, tip = (QtCore.QPointF(*p) for p in self.arrow)
        back = (start - tip) / 46.
        cross = QtCore.QPointF(-back.y(), back.x())
        arrowhead = QtGui.QPolygonF([tip, tip + back * 13 + cross * 7, tip + back * 13 - cross * 7])
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.Antialiasing)
        tone = QtGui.QColor('#c1f8ff' if self.active else '#67e2f6')
        for color, width in ((QtGui.QColor('#102739'), 7.), (tone, 3.)):
            painter.setPen(QtGui.QPen(color, width, QtCore.Qt.SolidLine, QtCore.Qt.RoundCap))
            painter.drawLine(start, tip + back * 6)
        painter.setPen(QtGui.QPen(QtGui.QColor('#102739'), 1.5))
        painter.setBrush(tone)
        painter.drawPolygon(arrowhead)


@dataclass
class _Drag:
    calculator: BezierZDrag
    plane: object
    field_start: float


class MeshCutNormalHandle(QtCore.QObject):
    def __init__(self, dialog, view, navigation, geometry, active, valid):
        super().__init__(dialog)
        self.dialog, self.view, self.navigation = dialog, view, navigation
        self.active, self.valid = active, valid
        points = geometry.points
        low, high = points.min(axis=0), points.max(axis=0)
        self.center = low + (high - low) / 2.
        self.length = max(float(np.linalg.norm(high - low)) * .2, 1.e-6)
        self.overlay = _ArrowOverlay(view)
        self.overlay.setObjectName('meshCutNormalArrow')
        self.frame = None
        self.drag = None
        self.swallow_release = False
        self.render_key = None
        self.window = view.window()
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(40)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        view.installEventFilter(self)
        if self.window is not view:
            self.window.installEventFilter(self)

    def enabled(self):
        return (self.view.isVisible() and self.active() and not self.dialog.pick_face.isChecked()
                and getattr(self.navigation, 'mode', None) is None)

    def refresh(self):
        plane, offset, _ = self.dialog.options()
        pose = camera_pose(self.view)
        enabled = self.enabled()
        if self.drag is not None and (not enabled or plane != self.drag.plane
                                      or pose != self.drag.calculator.pose):
            self.finish(restore=True)
            plane, offset, _ = self.dialog.options()
        key = (plane, offset, pose, enabled, self.drag is not None)
        if key == self.render_key:
            return
        self.render_key = key
        self.frame = None
        arrow = None
        if enabled and self.valid():
            anchor, normal = mesh_cut_handle_frame(plane, offset, self.center)
            start = project(self.view, anchor)
            if start is not None:
                try:
                    point = QtCore.QPointF(*start[:2])
                    drag = BezierZDrag(self.view, point, anchor, self.length, normal, minimum_view_dot=0.)
                    tip = start[:2] + drag.screen_axis * 46.
                    if all(self.view.rect().adjusted(9, 9, -9, -9).contains(QtCore.QPointF(*p).toPoint())
                           for p in (start[:2], tip)):
                        arrow = start[:2], tip
                        self.frame = anchor, normal
                except ValueError:
                    pass  # A foreshortened axis is still editable through the spin box.
        self.overlay.setGeometry(self.view.rect())
        self.overlay.display(arrow, self.drag is not None)

    def finish(self, *, restore):
        was, self.drag = self.drag, None
        if was is not None and restore:
            self.dialog.offset.setValue(was.field_start)

    def close(self):
        self.timer.stop()
        self.view.removeEventFilter(self)
        if self.window is not self.view:
            self.window.removeEventFilter(self)
        self.finish(restore=True)
        self.overlay.hide()
        self.overlay.deleteLater()

    def eventFilter(self, watched, event):
        et = QtCore.QEvent.Type
        kind = event.type()
        left = QtCore.Qt.LeftButton
        plain = QtCore.Qt.NoModifier
        if self.drag is not None:
            if kind in (et.ShortcutOverride, et.KeyPress) and event.key() == QtCore.Qt.Key_Escape:
                if kind == et.KeyPress:
                    self.finish(restore=True)
                    self.refresh()
                event.accept()
                return True
            if kind in (et.WindowDeactivate, et.Hide, et.Leave, et.UngrabMouse, et.Resize, et.Wheel):
                self.finish(restore=True)
                self.refresh()
        if watched is not self.view:
            return False
        if kind == et.MouseButtonRelease and event.button() == left and self.swallow_release:
            self.swallow_release = False
            if self.drag is not None:
                self._move(event)
                self.finish(restore=False)
                self.refresh()
            return True
        if kind == et.MouseMove and self.drag is not None:
            if event.buttons() != left:
                self.finish(restore=True)
            else:
                self._move(event)
            self.refresh()
            return True
        if kind in (et.MouseButtonPress, et.MouseButtonDblClick):
            self.finish(restore=True)
            if event.button() == left:
                self.swallow_release = False
            reserved = getattr(self.navigation, 'reserves_mouse_press', None)
            if (event.buttons() != left or event.modifiers() != plain or not self.enabled()
                    or (callable(reserved) and reserved(event)) or not self.valid()):
                return False
            self.refresh()
            if self.frame is None:
                return False
            pos = np.array((event.position().x(), event.position().y()))
            start, tip = self.overlay.arrow
            # Only the arrowhead is draggable; the tail cannot steal a scene click.
            if np.linalg.norm(pos - (tip + (start - tip) * .17)) > 10.:
                return False
            anchor, normal = self.frame
            try:
                calculator = BezierZDrag(self.view, event.position(), anchor, self.length,
                                         normal, minimum_view_dot=0.)
            except ValueError:
                return False
            self.drag = _Drag(calculator, self.dialog.plane.currentData(), self.dialog.offset.value())
            self.swallow_release = True
            self.view.setFocus(QtCore.Qt.MouseFocusReason)
            self.refresh()
            return True
        return False

    def _move(self, event):
        state = self.drag
        if (event.modifiers() != QtCore.Qt.NoModifier or not self.view.rect().contains(event.position().toPoint())
                or not self.enabled() or not self.valid() or self.dialog.plane.currentData() != state.plane):
            self.finish(restore=True)
            return
        delta = state.calculator.delta(event.position())
        if delta is None:
            self.finish(restore=True)
            return
        field = self.dialog.offset
        target = state.field_start + delta / self.dialog.factor
        if field.minimum() <= target <= field.maximum():
            field.setValue(target)
        else:
            self.finish(restore=True)
