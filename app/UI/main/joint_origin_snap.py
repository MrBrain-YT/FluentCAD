"""Scoped native Joint Origin snap picker. No global selection modifiers."""
from dataclasses import dataclass
import math

import build123d as cad
import numpy as np
import pyvista as pv
from vtkmodules.vtkRenderingCore import vtkActor, vtkPolyDataMapper
from PySide6 import QtCore, QtWidgets

from UI.model.cylindrical_surface_offset import cylindrical_rectangle
from UI.model.joint_circle_center import _circle
from UI.model.joint_face_center import _trim_centroid
from UI.model.joint_origin import (JOINT_CIRCLE_CENTER, JOINT_FACE_CENTER, JOINT_ORIGIN,
                                   prepare_joint_circle_center,
                                   prepare_joint_face_center, prepare_joint_origin)


TITLE = 'Joint Origin…'
_HINT = 'Hover over a planar face or cylindrical wall. Hold Ctrl to keep its snap points.'
_MARKER = 'joint-origin-snap-candidates'
_SELECTED = 'joint-origin-snap-selected'


@dataclass(frozen=True)
class JointSnap:
    kind: str
    index: int
    xyz: tuple[float, float, float]


def shape_indices(shapes):
    buckets = {}
    for index, shape in enumerate(shapes):
        buckets.setdefault(hash(shape.wrapped), []).append((index, shape))
    return buckets


def face_joint_snaps(face, index, vertices):
    if face.geom_type != cad.GeomType.PLANE or not face.is_valid:
        return ()
    result = []
    try:
        center, _ = _trim_centroid(face)
        result.append(JointSnap(JOINT_FACE_CENTER, index, tuple(center)))
    except ValueError:
        pass  # A hole or concave trim may exclude its exact area centroid.
    corners = tuple(face.vertices())
    if len(corners) <= 64:
        for vertex in corners:
            # Do not silently choose another body's coincident vertex.
            matches = [i for i, item in vertices.get(hash(vertex.wrapped), ()) if item.is_same(vertex)]
            if len(matches) == 1:
                result.append(JointSnap(JOINT_ORIGIN, matches[0], tuple(vertex.center())))
    return tuple(result)


def cylindrical_joint_snaps(face, edges):
    try:
        _, _, full, _, _ = cylindrical_rectangle(face)
        rims = [edge for edge in face.edges() if edge.geom_type == cad.GeomType.CIRCLE]
        if not full or len(rims) != 2:
            return ()
        result = []
        for edge in rims:
            matches = [i for i, item in edges.get(hash(edge.wrapped), ()) if item.is_same(edge)]
            if len(matches) != 1:
                return ()
            center = _circle(edge).Location().Coord()
            result.append(JointSnap(JOINT_CIRCLE_CENTER, matches[0], tuple(center)))
        return tuple(result)
    except ValueError:
        return ()


class JointOriginSnapDialog(QtWidgets.QDialog):
    def __init__(self, owner, current):
        super().__init__(owner.window)
        self.owner, self.current = owner, current
        self.manager = owner.action_manager
        self.plotter = self.manager.plotter
        self.graph = self.manager.parametric_graph
        self.tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        self.selected = None
        self.staged = None
        self.face = -1
        self.over = False
        self.pinned = False
        self.mark_state = None
        self.through = {}
        self.snaps = ()
        self.cache = {}
        self.faces = tuple(self.graph.latest_solid.faces())
        self.vertices = tuple(self.graph.latest_solid.vertices())
        self.vertex_indices = shape_indices(self.vertices)
        self.edges = tuple(self.graph.latest_solid.edges())
        self.edge_indices = shape_indices(self.edges)
        self.setWindowTitle(self.tr(TITLE))
        self.setProperty('anchorUnderCube', True)
        layout = QtWidgets.QFormLayout(self)
        self.name = QtWidgets.QLineEdit(self.tr('Joint Origin'))
        self.name.setMaxLength(80)
        layout.addRow(self.tr('Name'), self.name)
        self.message = QtWidgets.QLabel(self.tr(_HINT))
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addRow(self.message)
        self.pin_status = QtWidgets.QLabel(self.tr('Snap points locked to the current face.'))
        self.pin_status.setWordWrap(True)
        self.pin_status.hide()
        layout.addRow(self.pin_status)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.ok.setEnabled(False)
        self.reselect = buttons.addButton(self.tr('Clear Snap Selection'), QtWidgets.QDialogButtonBox.ResetRole)
        self.reselect.setEnabled(False)
        self.reselect.clicked.connect(self.clear_selection)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.name.textChanged.connect(self.validate)
        layout.addRow(buttons)

    def validate(self):
        title = self.name.text().strip()
        self.ok.setEnabled(self.staged is not None and 1 <= len(title) <= 80 and title.isprintable())
        self.reselect.setEnabled(self.staged is not None)

    def accept(self):
        if self.ok.isEnabled() and self.current():
            super().accept()

    def marks(self, name, snaps, color, size, *, through=False):
        if name in self.through:
            renderer, actor = self.through.pop(name)
            renderer.RemoveActor(actor)
        self.plotter.remove_actor(name, render=False)
        if snaps and through:
            mapper = vtkPolyDataMapper()
            mapper.SetInputData(pv.PolyData(np.asarray([s.xyz for s in snaps], dtype=float)))
            actor = vtkActor()
            actor.SetMapper(mapper)
            actor.PickableOff()
            actor.UseBoundsOff()
            prop = actor.GetProperty()
            prop.SetColor(pv.Color(color).float_rgb)
            prop.SetPointSize(size)
            prop.SetRenderPointsAsSpheres(True)
            prop.LightingOff()
            renderer = self.manager._viewport_overlay_renderer()
            renderer.AddActor(actor)
            self.through[name] = renderer, actor
        elif snaps:
            actor = self.plotter.add_points(np.array([s.xyz for s in snaps]), name=name, color=color,
                                            point_size=size, render_points_as_spheres=True, pickable=False,
                                            reset_camera=False, render=False)
            mapper = actor.GetMapper()
            mapper.SetResolveCoincidentTopologyToPolygonOffset()
            mapper.SetRelativeCoincidentTopologyPointOffsetParameter(-5.)
        self.plotter.render()

    def clear(self):
        for renderer, actor in self.through.values():
            renderer.RemoveActor(actor)
        self.through.clear()
        for name in (_MARKER, _SELECTED):
            self.plotter.remove_actor(name, render=False)
        self.plotter.render()

    def set_face(self, face):
        if face == self.face:
            return
        self.face = face
        if face < 0:
            self.snaps = ()
        else:
            if face not in self.cache:
                if len(self.cache) >= 128:
                    self.cache.pop(next(iter(self.cache)))
                shape = self.faces[face]
                self.cache[face] = (cylindrical_joint_snaps(shape, self.edge_indices)
                                    if shape.geom_type == cad.GeomType.CYLINDER else
                                    face_joint_snaps(shape, face, self.vertex_indices))
            self.snaps = self.cache[face]
        self.update_markers()

    def update_markers(self):
        through = bool(self.snaps and self.snaps[0].kind == JOINT_CIRCLE_CENTER)
        active = self.snaps if not through or self.pinned and self.manager.section_obscures_pick is None else ()
        state = (active, through)
        if state != self.mark_state:
            self.mark_state = state
            self.marks(_MARKER, active, '#ffd477', 10, through=through)


    def choose(self, snap):
        try:
            prepare = {JOINT_FACE_CENTER: prepare_joint_face_center, JOINT_CIRCLE_CENTER: prepare_joint_circle_center,
                       JOINT_ORIGIN: prepare_joint_origin}[snap.kind]
            source, args = prepare(self.graph, snap.index)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.tr(str(exc)))
            return
        self.staged = snap.kind, source, args
        self.selected = snap
        self.marks(_SELECTED, (snap,), '#55e6e3', 15, through=snap.kind == JOINT_CIRCLE_CENTER)
        self.message.setText(self.tr({JOINT_FACE_CENTER: 'Face center selected.',
                                     JOINT_CIRCLE_CENTER: 'Circular rim center selected.',
                                     JOINT_ORIGIN: 'Vertex selected.'}[snap.kind]))
        self.validate()

    def clear_selection(self):
        self.staged = None
        self.selected = None
        self.marks(_SELECTED, (), '#55e6e3', 15)
        self.message.setText(self.tr(_HINT))
        self.validate()

    def prime(self):
        vertices = self.manager.selected_vertices
        edges = self.manager.selected_edge_indices
        faces = self.manager.selected_face_ids
        if len(vertices) + len(edges) + len(faces) != 1:
            return
        if vertices:
            point, = vertices
            matches = [i for i, vertex in enumerate(self.vertices)
                       if math.dist(tuple(vertex.center()), point) <= 1.e-7]
            if len(matches) == 1:
                index, = matches
                self.choose(JointSnap(JOINT_ORIGIN, index, tuple(self.vertices[index].center())))
        elif edges:
            index, = edges
            if 0 <= index < len(self.edges):
                try:
                    circle = _circle(self.edges[index])
                except ValueError:
                    return
                self.choose(JointSnap(JOINT_CIRCLE_CENTER, index, circle.Location().Coord()))
        elif faces:
            index, = faces
            if 0 <= index < len(self.faces):
                center = next((snap for snap in face_joint_snaps(self.faces[index], index, self.vertex_indices)
                               if snap.kind == JOINT_FACE_CENTER), None)
                if center is not None:
                    self.choose(center)

    def viewport_hover(self, ctrl=None):
        self.over = True
        if not self.current(fast=True):
            self.set_face(-1)
            self.pin_status.hide()
            if self.staged is not None:
                self.clear_selection()
            return
        actor = self.plotter.actors.get('main_part')
        ctrl = self.manager.control_modifier_active() if ctrl is None else ctrl
        self.pinned = ctrl
        if actor is None or not actor.GetVisibility() or not actor.GetPickable():
            self.set_face(-1)
        elif not ctrl or self.face < 0:
            index, _ = self.manager._get_face_under_mouse(actor)
            self.set_face(index if 0 <= index < len(self.faces) else -1)
        self.update_markers()
        if self.through:
            self.manager._viewport_overlay_renderer()
        self.pin_status.setVisible(ctrl and bool(self.mark_state and self.mark_state[0]))

    def viewport_pick(self):
        self.viewport_hover()
        if not self.mark_state or not self.mark_state[0]:
            return
        renderer = self.plotter.renderer
        x, y = self.plotter.iren.get_event_position()
        canvas = getattr(self, 'canvas', None)
        ratio = canvas.devicePixelRatioF() if isinstance(canvas, QtWidgets.QWidget) else 1.
        distances = []
        for snap in self.mark_state[0]:
            renderer.SetWorldPoint(*snap.xyz, 1.)
            renderer.WorldToDisplay()
            sx, sy, depth = renderer.GetDisplayPoint()
            distance = math.hypot(sx - x, sy - y)
            if 0. <= depth <= 1. and distance <= 11. * ratio:
                distances.append((distance, snap))
        distances.sort(key=lambda pair: pair[0])
        if distances and (len(distances) == 1 or distances[1][0] - distances[0][0] > .75 * ratio):
            self.choose(distances[0][1])
        else:
            self.message.setText(self.tr('Click near one distinct snap marker.'))

    def eventFilter(self, watched, event):
        if watched is getattr(self, 'canvas', None):
            if event.type() in (QtCore.QEvent.Leave, QtCore.QEvent.FocusOut):
                self.over = False
                self.pinned = False
                self.set_face(-1)
                self.pin_status.hide()
            elif (self.over and event.type() in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease)
                  and event.key() == QtCore.Qt.Key_Control and not event.isAutoRepeat()):
                self.viewport_hover(ctrl=event.type() == QtCore.QEvent.KeyPress)
        return super().eventFilter(watched, event)


def open_joint_origin_snap(owner, install):
    manager = owner.action_manager
    graph, part = manager.parametric_graph, manager.current_part
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if not owner._direct_model_allowed() or graph is None or part is None or graph.latest_solid is not part:
        owner.report_status(tr('Open an active parametric solid before creating a Joint Origin.'))
        return False
    document = getattr(getattr(owner, 'documents', None), 'current', None)
    data = graph.to_data()
    occurrence = manager.active_component_occurrence

    def current(*, fast=False):
        return (owner.action_manager is manager and manager.parametric_graph is graph and manager.current_part is part
                and getattr(getattr(owner, 'documents', None), 'current', None) is document
                and manager.active_component_occurrence == occurrence and (fast or graph.to_data() == data))

    dialog = JointOriginSnapDialog(owner, current)
    canvas = dialog.canvas = getattr(owner, 'plotter', None)
    filtered = isinstance(canvas, QtWidgets.QWidget)
    if filtered:
        canvas.installEventFilter(dialog)
    old_lock, old_click, old_hover = manager.interaction_locked, manager.operation_scene_click, manager.operation_scene_hover
    try:
        try:
            dialog.prime()
            manager.clear_scene_hover()
            manager.interaction_locked = True
            manager.operation_scene_click, manager.operation_scene_hover = dialog.viewport_pick, dialog.viewport_hover
            answer = owner.exec_viewport_tool(dialog)
        finally:
            manager.interaction_locked = old_lock
            manager.operation_scene_click, manager.operation_scene_hover = old_click, old_hover
        if answer != QtWidgets.QDialog.Accepted or dialog.staged is None:
            return False
        if not current() or not owner._direct_model_allowed():
            owner.report_status(tr('The model changed. Reopen Joint Origin.'))
            return False
        return install(dialog.name.text().strip(), *dialog.staged)
    finally:
        if filtered:
            canvas.removeEventFilter(dialog)
        dialog.clear()
        dialog.deleteLater()
