"""Transactional Offset Plane editor with real plane/point selection and preview."""
from dataclasses import replace
import math

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.construction_pick import (
    choose_reference, pick_construction_point, pick_reference_actor, viewport_datum_actors,
)
from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.construction_display import DISPLAY_EXTENT, ExtentFrame, extend_datum_actor, forget_datum_actor
from UI.model.construction_geometry import (
    OFFSET_TO_OBJECT, build_construction, plane_from_selection, selected_construction_references,
)
from UI.model.construction_size import fitted_plane_mesh
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.sketch_constraint_badges import ConstraintBadges
from UI.model.surface_construction_axis import (
    SURFACE_OFFSET_DISTANCE, SURFACE_OFFSET_METHODS, SURFACE_OFFSET_TO_OBJECT, SURFACE_PLANE,
    planar_surface_selection,
)


ORIGINS = {'XY': (0, 0, 1), 'XZ': (0, 1, 0), 'YZ': (1, 0, 0)}


def origin_reference(name):
    return {'kind': 'plane', 'origin': [0, 0, 0], 'normal': list(ORIGINS[name])}


class OffsetPlaneDialog(QtWidgets.QDialog):
    def __init__(self, manager, parent=None, *, editing=None, translate=None):
        super().__init__(parent)
        self.manager, self.plotter, self.editing = manager, manager.plotter, editing
        self.original = manager.parametric_graph
        self.graph = self.original if self.original is not None else FeatureGraph()
        self.translate = translate or (lambda value: value)
        text = self.translate
        self.feature = editing or Feature.create('Offset Plane', 'datum_plane', {})
        features = self.graph.features
        boundary = next((i for i, feature in enumerate(features) if feature.id == self.feature.id), len(features))
        self.eligible = {feature.id for feature in features[:boundary] if feature.id in self.graph.results}
        self.variables = self.graph.values_for(editing.id) if editing else self.graph.values_for()
        self.preview = self.candidate = self.plane = self.pick = self.drag = None
        self.badges = ConstraintBadges(self.plotter)
        self.clip_before = self.clip_preview = None
        self.setWindowTitle(text('Edit Offset Plane' if editing else 'Offset Plane'))
        layout = QtWidgets.QVBoxLayout(self)
        self.form = QtWidgets.QFormLayout()
        self.base, self.target, self.extent, self.resize_display = (QtWidgets.QComboBox() for _ in range(4))
        self.base.setAccessibleName(text('Base plane'))
        self.target.setAccessibleName(text('Offset reference point'))
        self.extent.addItem(text('Distance'), 'offset')
        self.extent.addItem(text('To Object'), OFFSET_TO_OBJECT)
        self.target.addItem(text('Select a point…'), None)
        for name in ORIGINS:
            self.base.addItem(text(f'{name} at origin'), origin_reference(name))
        for index, feature in enumerate(features[:boundary], 1):
            result = self.graph.results.get(feature.id)
            if isinstance(result, cad.Plane):
                self.base.addItem(f'{index}. {feature.name}', {'kind': 'plane', 'feature_id': feature.id})
            elif feature.kind == 'datum_point' and isinstance(result, cad.Vector):
                self.target.addItem(f'{index}. {feature.name}', {'kind': 'datum_point', 'feature_id': feature.id})
        points, planes, _ = selected_construction_references(manager, body_local_planes=True, body_local_vertices=True) if (
            self.original is not None) else ((), (), ())
        params = editing.parameters if editing else {}
        self.resize_display.addItem(text('Default'), 'default')
        self.resize_display.addItem(text('Extended'), 'extended')
        self.resize_display.setCurrentIndex(self.resize_display.findData(params.get(DISPLAY_EXTENT, 'default')))
        refs = params.get('references', ())
        self.saved_base = refs[0] if refs else None
        self.surface_witnesses = {}
        if refs:
            self.choose(self.base, refs[0], text('Saved base plane'))
            if len(refs) == 2:
                self.choose(self.target, refs[1], text('Saved reference point'))
        else:
            selection = getattr(manager, 'project_selection', None)
            if self.original is not None and selection is not None:
                try:
                    surfaces = selection.selected_native_surfaces()
                except ValueError:
                    surfaces = ()
                for display in surfaces:
                    source = manager.visible_planar_surface(display.identity)
                    if source is not None and display.identity in self.eligible and source.native is display.native:
                        planes = [*planes, self.capture_surface(source)]
            if len(planes) == 1:
                self.choose(self.base, planes[0], text('Selected base plane'))
            if len(points) == 1:
                self.choose(self.target, points[0], text('Selected reference point'))
        self.extent.setCurrentIndex(1 if params.get('method') in (OFFSET_TO_OBJECT, SURFACE_OFFSET_TO_OBJECT) else 0)
        self.distance = ExpressionSpinBox()
        self.distance.setRange(-1e6, 1e6)
        self.distance.setDecimals(6)
        self.distance.setKeyboardTracking(False)
        self.distance.set_length_unit(manager.document_units)
        self.distance.load_parameter(params.get('offset', 0.), self.variables)
        self.pick_base = QtWidgets.QPushButton(text('Pick Plane in Canvas'))
        self.pick_target = QtWidgets.QPushButton(text('Pick Point in Canvas'))
        self.pick_base.setCheckable(True)
        self.pick_target.setCheckable(True)
        self.form.addRow(text('Base plane'), self.base)
        self.form.addRow(self.pick_base)
        self.form.addRow(text('Extent'), self.extent)
        self.form.addRow(text('Offset reference point'), self.target)
        self.form.addRow(self.pick_target)
        self.form.addRow(text('Offset'), self.distance)
        self.form.addRow(text('Resize'), self.resize_display)
        layout.addLayout(self.form)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        for combo in (self.base, self.target, self.extent, self.resize_display):
            combo.currentIndexChanged.connect(self.update_preview)
        self.distance.valueChanged.connect(self.update_preview)
        self.pick_base.toggled.connect(lambda marked: self.pick_mode('base', marked))
        self.pick_target.toggled.connect(lambda marked: self.pick_mode('target', marked))

    choose = staticmethod(choose_reference)

    def alive(self):
        return self.manager.parametric_graph is self.original and self.manager.plotter is self.plotter

    def capture_surface(self, source):
        reference = planar_surface_selection(source)
        self.surface_witnesses[source.identity] = source.native
        return reference

    def params(self):
        mode = self.extent.currentData()
        base = self.base.currentData()
        refs = [base]
        if mode == OFFSET_TO_OBJECT:
            if self.target.currentData() is None:
                raise ValueError('Select a sketch point, construction point or model vertex.')
            refs.append(self.target.currentData())
        if base.get('kind') == SURFACE_PLANE:
            if base != self.saved_base:
                identity = base['reference']['feature_id']
                current = self.manager.visible_planar_surface(identity)
                if current is None or self.surface_witnesses.get(identity) is not current.native:
                    raise ValueError('The selected support surface changed or is hidden. Select it again.')
            mode = SURFACE_OFFSET_TO_OBJECT if mode == OFFSET_TO_OBJECT else SURFACE_OFFSET_DISTANCE
        params = {'method': mode, 'references': refs, 'offset': self.distance.stored_expression() or self.distance.value()}
        if self.resize_display.currentData() == 'extended':
            params[DISPLAY_EXTENT] = 'extended'
        datum = replace(self.feature, parameters=params)
        if feature_dependencies(datum) - self.eligible:
            raise ValueError('The selected reference cannot be used at this timeline position.')
        return datum

    def update_preview(self, *_):
        target = self.extent.currentData() == OFFSET_TO_OBJECT
        self.form.setRowVisible(self.target, target)
        self.form.setRowVisible(self.pick_target, target)
        if not target and self.pick == 'target':
            self.pick_target.setChecked(False)
        self.clear()
        self.plane = None
        try:
            if not self.alive():
                raise ValueError('The document changed. Open Offset Plane again.')
            from UI.model.construction_display import construction_parameters

            feature = self.params()
            result = build_construction('datum_plane', construction_parameters(feature), self.graph.results,
                                        self.graph.body_names, self.number)
            self.plane = result
            mesh = fitted_plane_mesh(self.graph, feature, result)
            self.include_in_clip(mesh.points)
            self.preview = self.manager._highlight_geometry(mesh, '#51b4de', opacity=.37)
            self.preview.UseBoundsOff()
            if self.resize_display.currentData() == 'extended':
                extend_datum_actor(self.preview, self.plotter.renderer, ExtentFrame.from_datum(result))
            if self.pick is None and not self.distance.stored_expression():
                self.badges.add('offset', tuple(result.origin), 'offset', 0, self.drag is not None)
            self.message.clear()
        except (ValueError, KeyError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
        if self.pick is not None:
            self.message.setText(self.translate('Click a planar face, surface or guide plane.' if self.pick == 'base'
                                               else 'Click a visible named point or model vertex.'))
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.plane is not None)
        self.plotter.render()

    def number(self, value):
        from UI.model.expressions import evaluate_expression
        return evaluate_expression(value, self.variables) if isinstance(value, str) else float(value)

    def pick_mode(self, kind, marked):
        if marked:
            other = self.pick_target if kind == 'base' else self.pick_base
            with QtCore.QSignalBlocker(other):
                other.setChecked(False)
            self.pick, self.drag = kind, None
        elif self.pick == kind:
            self.pick = None
        self.update_preview()

    def pick_plane_ref(self):
        candidates = {key: actor for key, actor in viewport_datum_actors(self.manager).items()
                      if key[0] == 'origin' or key[0] == 'datum' and key[1] in self.eligible
                      and isinstance(self.graph.results.get(key[1]), cad.Plane)}
        if (key := pick_reference_actor(self.manager, candidates)) is not None:
            return origin_reference(key[1]) if key[0] == 'origin' else {'kind': 'plane', 'feature_id': key[1]}
        hit, _ = self.manager.pick_plane_support_geometry(require_unique_surface=True)
        if hit is None:
            raise ValueError('Select an earlier planar support.')
        if hit[0] == 'surface_plane':
            surface = self.manager.visible_planar_surface(hit[1])
            if surface is None or hit[1] not in self.eligible:
                raise ValueError('Select an earlier visible planar surface.')
            return self.capture_surface(surface)
        if hit[0] != 'face':
            raise ValueError('Select an earlier planar support.')
        face_index = int(hit[1])
        shape, source = self.graph.latest_solid, self.graph.latest_solid_id
        if shape is None or shape is not self.manager.current_part or source not in self.eligible:
            raise ValueError('Select an earlier planar support.')
        reference = make_reference(source, shape, 'face', face_index, self.graph.body_names.get(source), body_frame=True)
        ref = {'kind': 'face', 'reference': reference}
        plane_from_selection(ref, self.graph.results, self.graph.body_names)
        return ref

    def pick_point_ref(self):
        return pick_construction_point(self.manager, self.graph, self.eligible)

    def pointer(self):
        return np.asarray(self.plotter.iren.get_event_position(), dtype=float)

    def display(self, point):
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(*point, 1.)
        renderer.WorldToDisplay()
        return np.asarray(renderer.GetDisplayPoint()[:2], dtype=float)

    def scene_click(self):
        if not self.alive():
            return False
        if self.pick is not None:
            kind = self.pick
            try:
                ref = self.pick_plane_ref() if kind == 'base' else self.pick_point_ref()
                self.choose(self.base if kind == 'base' else self.target, ref,
                            self.translate('Picked planar support' if kind == 'base' else 'Picked reference point'))
                (self.pick_base if kind == 'base' else self.pick_target).setChecked(False)
                return True
            except (ValueError, RuntimeError, IndexError) as exc:
                self.message.setText(self.translate(str(exc)))
                return False
        if self.plane is None or self.badges.hit(self.pointer()) != 'offset':
            return False
        world = self.plane.origin
        axis = self.display(world + self.plane.z_dir) - self.display(world)
        if not np.isfinite(axis).all() or np.linalg.norm(axis) < .15:
            self.message.setText(self.translate('Orbit to see the normal handle or enter the distance.'))
            return False
        self.drag = self.pointer(), axis, self.distance.value()
        self.badges.style('offset', selected=True)
        self.plotter.render()
        return True

    def scene_move(self):
        if self.drag is not None:
            start, axis, distance = self.drag
            value = distance + float((self.pointer() - start) @ axis / (axis @ axis))
            if math.isfinite(value):
                self.distance.setValue(value)

    def scene_release(self):
        if self.drag is not None:
            self.scene_move()
            self.drag = None
            self.badges.style('offset')
            self.plotter.render()

    def accept(self):
        if not self.distance.hasAcceptableInput() or not self.alive():
            return
        self.distance.interpretText()
        try:
            self.feature = self.params()
            self.candidate = (self.graph.replacing(self.feature) if self.editing else
                              self.graph.inserting(len(self.graph.features), [self.feature]))
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return
        super().accept()

    def include_in_clip(self, corners):
        camera = self.plotter.camera
        before = tuple(camera.GetClippingRange())
        view = np.asarray(camera.GetDirectionOfProjection())
        depth = (np.asarray(corners) - np.asarray(camera.GetPosition())) @ view
        if not camera.GetParallelProjection():
            depth = depth[depth > 0.]
        if len(depth):
            near = min(before[0], float(depth.min()) - .01)
            if not camera.GetParallelProjection():
                near = max(1e-8, near)
            far = max(before[1], float(depth.max()) + .01)
            if (near, far) != before:
                self.clip_before = before
                camera.SetClippingRange(near, far)
                self.clip_preview = tuple(camera.GetClippingRange())

    def clear(self):
        if self.clip_preview is not None:
            camera = self.plotter.camera
            if tuple(camera.GetClippingRange()) == self.clip_preview:
                camera.SetClippingRange(*self.clip_before)
            self.clip_before = self.clip_preview = None
        self.badges.close()
        if self.preview is not None:
            forget_datum_actor(self.preview)
            self.manager.highlight_renderer.RemoveActor(self.preview)
            self.preview = None
