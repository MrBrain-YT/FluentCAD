"""Model and construction point selection shared by Move creation and Timeline edit."""

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtWidgets
import pyvista as pv

from UI.main.scene_pick_field import allow_clear
from UI.model.referenced_move import named_move_frames
from UI.model.referenced_move_points import MODEL_ANCHOR_KINDS, resolve_move_point, serialize_move_point

POINT_LABELS = {'vertex': 'Solid vertex', 'midpoint': 'Straight edge midpoint', 'rim_center': 'Circular rim center'}


def populate_move_points(combo, graph, tr, *, fixed):
    for kind, label in POINT_LABELS.items():
        combo.addItem(tr(label), kind)
    if not fixed:
        return
    combo.addItem(tr('World Origin'), {'kind': 'origin'})
    for step in graph.features:
        if step.kind == 'datum_point' and isinstance(graph.results.get(step.id), cad.Vector):
            combo.addItem(step.name, {'kind': 'datum_point', 'source': step.id})
    for step in named_move_frames(graph.features, graph.results):
        combo.addItem(step.name + ' · ' + tr('Origin'), {'kind': 'frame_origin', 'source': step.id})


def _scene_vertex(manager, vertices, face):
    x, y = manager.plotter.iren.get_event_position()
    renderer = manager.plotter.renderer
    local = face.vertices()
    distances = []
    for i, vertex in enumerate(vertices):
        if any(vertex.is_same(item) for item in local):
            renderer.SetWorldPoint(*vertex.center(), 1.)
            renderer.WorldToDisplay()
            sx, sy, _ = renderer.GetDisplayPoint()
            distances.append(((sx-x)**2 + (sy-y)**2, i))
    distances.sort()
    if not distances or distances[0][0] >= 64 or (len(distances) > 1 and
                                                   abs(distances[0][0]-distances[1][0]) < 1.e-7):
        raise ValueError('Click a unique exact solid vertex.')
    return distances[0][1]


def pick_move_point(manager, shape, source, names, kind, face_index):
    faces = shape.faces()
    if not 0 <= face_index < len(faces):
        raise ValueError('Select an exact Move point.')
    face = faces[face_index]
    if kind == 'vertex':
        index = _scene_vertex(manager, shape.vertices(), face)
    else:
        edges = shape.edges()
        local = face.edges()
        geom = cad.GeomType.LINE if kind == 'midpoint' else cad.GeomType.CIRCLE
        candidates = [i for i, edge in enumerate(edges) if edge.geom_type == geom
                      and (kind == 'midpoint' or edge.is_closed) and any(edge.is_same(item) for item in local)]
        index = manager._nearest_edge(edges, candidates)
        if index is None:
            raise ValueError('Click closer to a straight edge.' if kind == 'midpoint' else
                             'Click closer to a complete circular rim.')
    return serialize_move_point(shape, source, names, kind, index)


class MovePointControls:
    def __init__(self, form, graph, tr, *, request, select, clear):
        self.graph = graph
        self.tr = tr
        self.form = form
        self.saved = {'source': None, 'destination': None}
        self.combos = {}
        self.buttons = {}
        self.markers = {}
        for role, name in (('source', 'Source Point'), ('destination', 'Destination Point')):
            combo = self.combos[role] = QtWidgets.QComboBox()
            combo.setObjectName('movePrecise' + role.title() + 'Kind')
            if graph is not None:
                populate_move_points(combo, graph, tr, fixed=role == 'destination')
            form.addRow(tr(name), combo)
            button = self.buttons[role] = QtWidgets.QPushButton()
            button.setObjectName('movePrecise' + role.title() + 'Pick')
            button.clicked.connect(lambda _checked=False, key=role: select(key))
            allow_clear(button, lambda key=role: clear(key))
            form.addRow(button)
            combo.currentIndexChanged.connect(lambda _index, key=role: request(key))

    def restore(self, role, anchor):
        if anchor is None:
            return
        self.saved[role] = anchor
        value = anchor['kind'] if anchor['kind'] in MODEL_ANCHOR_KINDS else anchor
        combo = self.combos[role]
        with QtCore.QSignalBlocker(combo):
            row = combo.findData(value)
            if row < 0:
                combo.addItem(self.tr('Unavailable construction object'), value)
                row = combo.count() - 1
            combo.setCurrentIndex(row)

    def needs_pick(self, role):
        return isinstance(self.combos[role].currentData(), str)

    def argument(self, role):
        kind = self.combos[role].currentData()
        if isinstance(kind, dict):
            return kind
        selected = self.saved[role]
        if selected is not None and selected.get('kind') == kind:
            return selected
        raise ValueError('Select an exact Move point.')

    def sync(self, *, active, destination, picking, available):
        for role in self.combos:
            show = active and (role == 'source' or destination)
            combo, button = self.combos[role], self.buttons[role]
            visible = show and self.needs_pick(role)
            self.form.setRowVisible(combo, show)
            self.form.setRowVisible(button, visible)
            combo.setEnabled(show)
            button.setEnabled(visible and available)
            caption = ('Click exact point geometry…' if role == picking else
                       'Point selected · Change' if self.saved[role] is not None and
                       self.saved[role]['kind'] == combo.currentData() else 'Select exact point')
            button.setText(self.tr(caption))

    def pick(self, manager, shape, source, names, role, indices, *, copying=False, actor=None):
        geometry = self.combos[role].currentData()
        if geometry not in MODEL_ANCHOR_KINDS:
            raise ValueError('Select an exact Move point.')
        face, _ = manager._get_face_under_mouse(actor) if actor is not None else manager._get_face_under_mouse()
        anchor = pick_move_point(manager, shape, source, names, geometry, face)
        _, owner = resolve_move_point(anchor, shape, source, names, self.graph.results, self.graph.features)
        if role == 'source' and owner not in indices:
            raise ValueError('Pick a source point on a selected body.')
        if role == 'destination' and owner in indices and not copying:
            raise ValueError('Pick a destination on a stationary body, or choose Create Copy.')
        self.saved[role] = anchor

    def show(self, manager, shape, source, names, *, roles):
        active = {}
        for role in roles:
            try:
                anchor = self.argument(role)
                point, _ = resolve_move_point(anchor, shape, source, names, self.graph.results,
                                             self.graph.features, fixed=role == 'destination')
            except (ValueError, RuntimeError):
                continue
            active[role] = tuple(point)
        for role in self.combos:
            saved = self.markers.get(role)
            if saved is not None and saved[0] != active.get(role):
                manager.highlight_renderer.RemoveActor(saved[1])
                del self.markers[role]
            if role in active and role not in self.markers:
                point = active[role]
                color = '#66b6ef' if role == 'source' else '#4fd690'
                actor = manager._highlight_geometry(pv.PolyData(np.asarray([point])), color, size=13)
                self.markers[role] = point, actor

    def clear(self, manager):
        for _point, actor in self.markers.values():
            manager.highlight_renderer.RemoveActor(actor)
        self.markers.clear()
