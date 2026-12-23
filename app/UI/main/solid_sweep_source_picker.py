"""Reviewed native tool and path selections for a docked Solid Sweep."""

from dataclasses import dataclass

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.model.geometry_references import make_reference
from UI.model.plane_along_path import (
    path_plane_references, sketch_chain_references, sketch_path_references, solid_chain_references,
)
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.solid_sweep_rotary_sector import ROTARY_SECTOR
from UI.model.solid_sweep_linear import BALL_TOOL, CLOSED_RING, SPHERE_PATH_CHAIN, full_sphere_tool


_PATH_TYPES = (cad.GeomType.LINE, cad.GeomType.CIRCLE)
_MAX_CURVES = 512
_MAX_SKETCHES = 256
_MODEL_EDGES = '_model_edges'
_SAVED_PATH = '_saved_path'


@dataclass(frozen=True)
class SweepPath:
    refs: list
    ball: bool
    ring: bool
    chain: bool
    rotary: bool = False

    def apply(self, args):
        args['references'] = self.refs
        for key, enabled in ((BALL_TOOL, self.ball), (CLOSED_RING, self.ring), (SPHERE_PATH_CHAIN, self.chain),
                             (ROTARY_SECTOR, self.rotary)):
            if enabled:
                args[key] = True
            else:
                args.pop(key, None)


def path_from_sketch(graph, feature_id, tokens, *, sphere, rotary=False):
    sketch = graph.results.get(feature_id)
    all_curves = projectable_sketch_curves(sketch)
    wanted = tuple(tokens)
    resolved = []
    for token in wanted:
        matches = [edge for key, edge in all_curves if key == token]
        if len(matches) != 1 or matches[0].geom_type not in _PATH_TYPES:
            raise ValueError('Choose stable straight segments or native circular curves.')
        resolved.append(matches[0])
    if not resolved:
        raise ValueError('Select a curve in the reviewed sketch.')
    if len(resolved) > 1:
        if not sphere or len(resolved) > 8:
            raise ValueError('Select one straight path, or a spherical tool with a tangent chain of up to eight curves.')
        return SweepPath(sketch_chain_references(sketch, feature_id, wanted), True, False, True)
    edge, = resolved
    key, = wanted
    if rotary and (sphere or edge.geom_type != cad.GeomType.CIRCLE or edge.is_closed):
        raise ValueError('Rotary Solid Sweep needs one open circular arc.')
    if not (sphere or rotary) and edge.geom_type != cad.GeomType.LINE:
        raise ValueError('A non-spherical Solid Sweep tool needs a straight path.')
    ring = sphere and edge.geom_type == cad.GeomType.CIRCLE and edge.is_closed
    refs = ([{'kind': 'sketch_curve', 'feature_id': feature_id, 'curve': key}] if ring
            else sketch_path_references(sketch, feature_id, key))
    return SweepPath(refs, sphere, ring, False, rotary)


def path_from_model_edges(shape, feature_id, names, picked, *, sphere, rotary=False):
    all_edges = list(shape.edges())
    if not picked or any(type(index) is not int or not 0 <= index < len(all_edges) for index in picked):
        raise ValueError('The selected model edge no longer exists.')
    if len(picked) > 1:
        if not sphere or len(picked) > 8 or any(all_edges[index].geom_type not in _PATH_TYPES for index in picked):
            raise ValueError('Select one model edge, or a spherical tool with up to eight tangent edges.')
        return SweepPath(solid_chain_references(shape, feature_id, names, picked), True, False, True)
    index, = picked
    edge = all_edges[index]
    if rotary and (sphere or edge.geom_type != cad.GeomType.CIRCLE or edge.is_closed):
        raise ValueError('Rotary Solid Sweep needs one open circular arc.')
    if edge.geom_type not in _PATH_TYPES or not (sphere or rotary) and edge.geom_type != cad.GeomType.LINE:
        raise ValueError('The model path must be a straight line or a circular curve for a sphere.')
    ring = sphere and edge.geom_type == cad.GeomType.CIRCLE and edge.is_closed
    refs = ([make_reference(feature_id, shape, 'edge', index, names, body_frame=True)] if ring
            else path_plane_references(shape, feature_id, names, index, extended=True))
    return SweepPath(refs, sphere, ring, False, rotary)


class SweepSourcePicker:
    def __init__(self, owner, graph, base_id, editing, translate, *, changed):
        self.graph = graph
        self.owner = owner
        self.translate = translate
        self.changed = changed
        self.base_id = base_id
        self.shape = graph.results[base_id]
        self.solids = list(self.shape.solids())
        self.names = tuple(graph.body_names.get(base_id, ()))
        self.saved = editing.parameters if editing else None
        self.rotary = bool(self.saved and self.saved.get(ROTARY_SECTOR))
        self.spheres = {}
        self.body_labels = {}
        self.catalog = {}
        browser = getattr(owner, 'model_browser', None)
        rows = getattr(browser, 'object_rows', {}) if base_id == graph.latest_solid_id else {}
        hidden = getattr(browser, 'hidden_bodies', set()) if rows else set()
        self.body = QtWidgets.QComboBox()
        self.body.setObjectName('solidSweepBody')
        self.body.addItem(translate('Select a tool body'), None)
        if len(self.names) != len(self.solids):
            raise ValueError('Solid Sweep requires stable source body identities.')
        for index, name in enumerate(self.names):
            if name and self.names.count(name) == 1 and (index not in hidden or self.saved and name == self.saved['body']):
                row = rows.get(('body', index))
                shown = row.text(0) if row is not None else f"{translate('Body')} {index + 1}"
                self.body.addItem(shown, name)
                self.body_labels[name] = shown
        if self.body.count() == 1:
            raise ValueError('Show at least one uniquely identified solid body to use as the tool.')
        preselected = tuple(sorted(owner.selected_body_targets()))
        wanted = self.saved['body'] if self.saved else self.names[preselected[0]] if (
            len(preselected) == 1 and 0 <= preselected[0] < len(self.names)) else None
        if wanted is None and self.body.count() == 2:
            wanted = self.body.itemData(1)
        self.body.setCurrentIndex(max(0, self.body.findData(wanted)))

        self.paths = QtWidgets.QComboBox()
        self.paths.setObjectName('solidSweepPathSource')
        self.paths.addItem(translate('Select a source sketch'), None)
        self.curves = QtWidgets.QListWidget()
        self.curves.setObjectName('solidSweepCurves')
        self.curves.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.curves.setMaximumHeight(110)
        manager = owner.action_manager
        _, curve_selection = manager.selected_sketch_operation_inputs()
        self.edge_selection = tuple(sorted(manager.selected_edge_indices)) if base_id == graph.latest_solid_id else ()
        if self.edge_selection:
            self.paths.addItem(translate('Use preselected model edges'), _MODEL_EDGES)
        if self.saved:
            self.paths.addItem(translate('Use the saved path'), _SAVED_PATH)
        step_index = getattr(editing, 'id', None)
        for position, step in enumerate(graph.features, 1):
            if step.id == step_index:
                break
            if len(self.catalog) >= _MAX_SKETCHES:
                break
            if (not step.kind.endswith('sketch') or step.id not in graph.results
                    or not (curves := projectable_sketch_curves(graph.results[step.id]))):
                continue
            open_curves = tuple((token, edge.geom_type, edge.is_closed) for token, edge in curves
                                if edge.geom_type in _PATH_TYPES)
            if 0 < len(open_curves) <= _MAX_CURVES:
                self.catalog[step.id] = open_curves
                self.paths.addItem(f'{position}. {step.name}', step.id)

        if self.saved:
            desired = _SAVED_PATH
        elif self.edge_selection and not curve_selection:
            desired = _MODEL_EDGES
        elif curve_selection and len({source for source, _ in curve_selection}) == 1:
            desired = curve_selection[0][0]
        elif len(self.catalog) == 1:
            desired = next(iter(self.catalog))
        else:
            desired = None
        self.paths.setCurrentIndex(max(0, self.paths.findData(desired)))
        self.refresh_paths({token for source, token in curve_selection if source == desired}, notify=False)
        self.paths.currentIndexChanged.connect(lambda *_: self.refresh_paths(set()))
        self.body.currentIndexChanged.connect(lambda *_: self.refresh_paths(self.selected_keys(), auto_select=False))
        self.curves.itemSelectionChanged.connect(changed)

    def is_sphere(self):
        body = self.body.currentData()
        if body is None:
            return False
        if body not in self.spheres:
            self.spheres[body] = full_sphere_tool(self.solids[self.names.index(body)]) is not None
        return self.spheres[body]

    def selected_keys(self):
        return {item.data(QtCore.Qt.UserRole) for item in self.curves.selectedItems()}

    def refresh_paths(self, selected, *, notify=True, auto_select=True):
        source = self.paths.currentData()
        items = self.catalog.get(source, ())
        # Clearing the body must not discard a circular path that is still
        # useful when another spherical tool is selected.
        accepts_curves = self.body.currentData() is None or self.is_sphere()
        with QtCore.QSignalBlocker(self.curves):
            self.curves.clear()
            for ordinal, (key, kind, closed) in enumerate(items, 1):
                label = self.translate('Line' if kind == cad.GeomType.LINE else 'Circle' if closed else 'Arc')
                row = QtWidgets.QListWidgetItem(f'{ordinal}. {label} · {key}')
                row.setData(QtCore.Qt.UserRole, key)
                row.setToolTip(key)
                eligible = (kind == cad.GeomType.CIRCLE and not closed if self.rotary and not self.is_sphere()
                            else kind == cad.GeomType.LINE or accepts_curves)
                if not eligible:
                    row.setFlags(row.flags() & ~QtCore.Qt.ItemIsEnabled & ~QtCore.Qt.ItemIsSelectable)
                self.curves.addItem(row)
                row.setSelected(key in selected and bool(row.flags() & QtCore.Qt.ItemIsEnabled))
            if auto_select and self.curves.count() == 1 and self.curves.item(0).flags() & QtCore.Qt.ItemIsEnabled:
                self.curves.item(0).setSelected(True)
        if notify:
            self.changed()

    def select_rotary(self, enabled):
        if self.rotary != enabled:
            self.rotary = enabled
            self.refresh_paths(self.selected_keys())

    def path(self):
        source = self.paths.currentData()
        sphere = self.is_sphere()
        if source == _SAVED_PATH:
            return SweepPath(self.saved['references'], bool(self.saved.get(BALL_TOOL)),
                             bool(self.saved.get(CLOSED_RING)), bool(self.saved.get(SPHERE_PATH_CHAIN)),
                             bool(self.saved.get(ROTARY_SECTOR)))
        if source == _MODEL_EDGES:
            return path_from_model_edges(self.shape, self.base_id, self.names, self.edge_selection, sphere=sphere, rotary=self.rotary and not sphere)
        if source is None:
            raise ValueError('Choose a source sketch or preselected model edges.')
        selected = self.selected_keys()
        ordered = tuple(token for token, _, _ in self.catalog.get(source, ()) if token in selected)
        return path_from_sketch(self.graph, source, ordered, sphere=sphere, rotary=self.rotary and not sphere)
