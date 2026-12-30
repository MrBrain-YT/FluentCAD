"""Qt viewport interaction for original control elements, in logical pixels."""

from math import hypot

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.bezier_z_drag import BezierPlaneDrag, BezierZDrag, camera_pose, project
from UI.main.form_t_mesh_editor import selected_anchors
from UI.main.shell_region_picker import SurfaceActorPicker


def _depth_at(triangle, x, y):
    a, b, c = triangle
    if a is None or b is None or c is None:
        return None
    dx, dy = x - a[0], y - a[1]
    bx, by = b[0] - a[0], b[1] - a[1]
    cx, cy = c[0] - a[0], c[1] - a[1]
    det = bx * cy - by * cx
    if abs(det) < 1.e-7:
        return None
    u, v = (dx * cy - dy * cx) / det, (bx * dy - by * dx) / det
    if min(u, v, 1. - u - v) >= -1.e-8:
        return (1. - u - v) * a[2] + u * b[2] + v * c[2]
    return None


def hit_element(view, preview, kind, position, obscured=None):
    if (preview.mode == 'smooth' or not view.rect().contains(position.toPoint())
            or kind not in preview.elements):
        return None
    x, y = position.x(), position.y()
    screen = {key: project(view, point) for key, point in preview.sites.items()}

    def face_hits(px, py):
        for face, triangle in preview.triangles:
            z = _depth_at(tuple(screen[k] for k in triangle), px, py)
            if z is not None:
                yield z, face

    hits = []
    if kind == 'face':
        hits = [(0., z, face, x, y) for z, face in face_hits(x, y)]
    else:
        for element in preview.elements[kind]:
            point = screen[element[0]]
            if point is None:
                continue
            if kind == 'edge':
                end = screen[element[1]]
                if end is None:
                    continue
                vector = end - point
                length2 = vector[0] ** 2 + vector[1] ** 2
                if length2 < 1.e-6:
                    continue
                t = ((x - point[0]) * vector[0] + (y - point[1]) * vector[1]) / length2
                point = point + min(1., max(0., t)) * vector
            px, py, z = point
            distance = hypot(x - px, y - py)
            if distance <= (8. if kind == 'vertex' else 6.) and 0 <= px < view.width() and 0 <= py < view.height():
                if preview.mode == 'cage' and any(d < z - 1.e-6 for d, _ in face_hits(px, py)):
                    continue
                hits.append((distance, z, element, px, py))
    if not hits:
        return None
    nearest = min(hit[0] for hit in hits)
    close = [hit for hit in hits if hit[0] <= nearest + .6]
    _, depth, best, px, py = min(close, key=lambda hit: hit[1])
    if any(element != best and abs(z - depth) < 1.e-7 for _, z, element, _, _ in close):
        return None  # shared edge / indistinguishable controls
    if obscured and obscured(px, py, depth):
        return None
    return best


class LocalDrag:
    """Constrain a group drag to one axis or a plane of the Form support."""

    def __init__(self, view, frame, preview, cursor, motion):
        axes = np.eye(3) if frame is None else np.array([tuple(frame.x_dir), tuple(frame.y_dir), tuple(frame.z_dir)])
        self.indices = ['xyz'.index(axis) for axis in motion]
        points = [preview.sites[key] for key in selected_anchors(preview.selection)]
        center = np.mean(points, axis=0)
        if len(self.indices) == 1:
            size = max(np.ptp(list(preview.sites.values()), axis=0))
            self.measure = BezierZDrag(view, cursor, center, size * .2, axes[self.indices[0]], minimum_view_dot=0.)
        else:
            self.measure = BezierPlaneDrag(view, cursor, center, axes[self.indices])

    def delta(self, cursor):
        value = self.measure.delta(cursor)
        if value is None:
            return None
        result = [0., 0., 0.]
        values = (value,) if len(self.indices) == 1 else value
        for index, distance in zip(self.indices, values, strict=True):
            result[index] = float(distance) if abs(distance) > 1.e-12 else 0.
        return result


class TMeshInput(QtCore.QObject):
    def __init__(self, owner, dialog, panel, preview, frame, current, on_drag, cancel_drag):
        super().__init__(dialog)
        self.owner, self.dialog, self.panel, self.preview = owner, dialog, panel, preview
        self.view, self.frame = preview.plotter, frame
        self.current, self.on_drag, self.cancel_drag = current, on_drag, cancel_drag
        self.navigation = getattr(owner, 'mouse_navigation', None)
        self.blockers = SurfaceActorPicker(owner.action_manager)
        self.press = self.drag = None
        self.owns_release = False
        self.tracking = None
        if isinstance(self.view, QtWidgets.QWidget):
            self.tracking = self.view.hasMouseTracking()
            self.view.setMouseTracking(True)
        self.app = QtWidgets.QApplication.instance()
        self.app.installEventFilter(self)
        dialog.setProperty('cancelPickBeforeClose', True)
        dialog.cancel_geometry_pick = self.interrupt

    def close(self):
        self.app.removeEventFilter(self)
        if self.tracking is not None:
            self.view.setMouseTracking(self.tracking)
        self.press = self.drag = None

    def active(self):
        host = getattr(self.owner, 'panel_inputs', None)
        return host.active_dialog is self.dialog if host is not None else self.dialog.isActiveWindow()

    def interrupt(self):
        busy = self.press is not None
        self.press = None
        if self.drag is not None:
            self.drag = None
            self.cancel_drag()
        if self.preview.hovered is not None:
            self.preview.mark_hover(None)
            self.view.render()
        return busy

    def obscured(self, x, y, depth):
        actors = getattr(self.owner.surface_body_scene, 'actors', {})
        candidates = (*actors.values(), self.view.actors.get('main_part'))
        opaque = [actor for actor in candidates if self.blockers._opaque(actor)]
        if not opaque:
            return False
        w, h = self.view.ren_win.GetSize()
        hit = self.blockers._pick(opaque, x * w / self.view.width(), h - 1 - y * h / self.view.height())
        return hit is not None and self.blockers._depth(hit[2]) < depth - 1.e-6

    def hit(self, cursor):
        return hit_element(self.view, self.preview, self.panel.kind.currentData(), cursor, self.obscured)

    def eventFilter(self, watched, event):
        et = QtCore.QEvent.Type
        qt = QtCore.Qt
        kind = event.type()
        if kind in (et.ShortcutOverride, et.KeyPress) and self.active():
            ctrl = qt.ControlModifier
            if event.key() == qt.Key_Escape and self.press:
                if kind == et.KeyPress:
                    self.interrupt()
            elif (event.key() in (qt.Key_Z, qt.Key_Y) and event.modifiers() == ctrl
                  or event.key() == qt.Key_Z and event.modifiers() == ctrl | qt.ShiftModifier):
                if kind == et.KeyPress and not event.isAutoRepeat():
                    self.interrupt()
                    undo = event.key() == qt.Key_Z and event.modifiers() == ctrl
                    (self.panel.undo if undo else self.panel.redo).click()
            else:
                return False
            event.accept()
            return True
        if watched is self.owner.window and kind == et.WindowDeactivate:
            self.interrupt()
        if watched is not self.view:
            return False
        if kind in (et.Hide, et.Resize, et.Leave, et.UngrabMouse, et.Wheel):
            self.interrupt()
            return False
        if kind not in (et.MouseButtonPress, et.MouseButtonDblClick, et.MouseMove, et.MouseButtonRelease):
            return False
        left = qt.LeftButton
        available = (self.active() and self.panel.pick.isEnabled() and self.panel.pick.isChecked()
                     and getattr(self.navigation, 'mode', None) is None and self.current())
        if kind in (et.MouseButtonPress, et.MouseButtonDblClick):
            self.interrupt()
            if event.button() != left:
                return False
            self.owns_release = False
            reserved = getattr(self.navigation, 'reserves_mouse_press', None)
            if (not available or event.buttons() != left or (reserved and reserved(event))
                    or event.modifiers() not in (qt.NoModifier, qt.ControlModifier, qt.ShiftModifier)):
                return False
            self.view.setFocus(qt.MouseFocusReason)
            self.press = (event.position(), event.modifiers(), camera_pose(self.view), self.hit(event.position()))
            self.owns_release = True
            return True
        if kind == et.MouseMove and not self.owns_release:
            if available and not event.buttons():
                hit = self.hit(event.position())
                if self.preview.hovered != hit:
                    self.preview.mark_hover(hit)
                    self.view.render()
            return False
        release = kind == et.MouseButtonRelease
        if not self.owns_release or release and event.button() != left:
            return False
        if release:
            self.owns_release = False
        if self.press is None:
            return True
        start, mods, pose, element = self.press
        cursor = event.position()
        if (not available or not self.view.rect().contains(cursor.toPoint()) or camera_pose(self.view) != pose
                or event.modifiers() != mods or not release and event.buttons() != left):
            self.interrupt()
            return True
        if self.drag is None and (cursor - start).manhattanLength() >= QtWidgets.QApplication.startDragDistance():
            if element is None or mods != qt.NoModifier or self.preview.chart.t_mesh is None:
                self.interrupt()
                return True
            if element not in self.preview.selection:
                self.panel.select(element)
            try:
                self.drag = LocalDrag(self.view, self.frame, self.preview, start, self.panel.drag_axis.currentData())
            except ValueError:
                self.interrupt()
                self.panel.warn_drag()
                return True
        if self.drag is not None:
            delta = self.drag.delta(cursor)
            if delta is None:
                self.interrupt()
            else:
                if release:
                    self.press = self.drag = None
                self.on_drag(delta, release)
        elif release:
            self.press = None
            self.panel.select(element, toggle=mods == qt.ControlModifier, extend=mods == qt.ShiftModifier)
        return True
