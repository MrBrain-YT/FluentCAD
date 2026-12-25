"""Transactional Plane at Angle with a resolved hinge, preview and angular grip."""
from dataclasses import replace
import math

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.construction_pick import choose_reference, pick_reference_actor, viewport_datum_actors
from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.move_plane_handle import pointer_on_plane
from UI.main.offset_plane_dialog import ORIGINS, origin_reference
from UI.model.construction_display import DISPLAY_EXTENT, ExtentFrame, extend_datum_actor, forget_datum_actor
from UI.model.construction_geometry import (
    ANGLE_PLANE, axis_from_selection, build_construction, plane_from_selection, selected_construction_references,
)
from UI.model.construction_size import fitted_plane_mesh
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.sketch_constraint_badges import ConstraintBadges
from UI.model.surface_construction_axis import SURFACE_ANGLE_PLANE, SURFACE_PLANE, planar_surface_selection


AXIS_REFS = frozenset(('coordinates', 'datum_axis', 'edge', 'sketch_curve'))


class AnglePlaneDialog(QtWidgets.QDialog):
    def __init__(self, manager, parent=None, *, editing=None, translate=None):
        super().__init__(parent)
        self.manager, self.plotter, self.editing = manager, manager.plotter, editing
        self.original = manager.parametric_graph
        self.graph = self.original if self.original is not None else FeatureGraph()
        self.translate = translate or (lambda value: value)
        text = self.translate
        self.feature = editing or Feature.create('Plane at Angle', 'datum_plane', {})
        self.setWindowTitle(text('Edit Plane at Angle' if editing else 'Plane at Angle'))
        self.preview = self.candidate = self.plane = self.picking = self.drag = None
        self.badges = ConstraintBadges(self.plotter)
        features = self.graph.features
        boundary = next((i for i, feature in enumerate(features) if feature.id == self.feature.id), len(features))
        self.eligible = {feature.id for feature in features[:boundary] if feature.id in self.graph.results}
        self.variables = self.graph.values_for(editing.id) if editing else self.graph.values_for()
        self.axes, self.bases, self.extent = (QtWidgets.QComboBox() for _ in range(3))
        self.inputs = {'axis': self.axes, 'base': self.bases}
        self.axes.addItem(text('Select a rotation axis…'), None)
        self.bases.addItem(text('Automatic orientation'), None)
        for label, direction in zip('XYZ', ((1, 0, 0), (0, 1, 0), (0, 0, 1)), strict=True):
            self.axes.addItem(f'{label} Origin', {'kind': 'coordinates', 'origin': [0, 0, 0], 'direction': list(direction)})
        for name in ORIGINS:
            self.bases.addItem(text(f'{name} at origin'), origin_reference(name))
        for index, feature in enumerate(features[:boundary], 1):
            result = self.graph.results.get(feature.id)
            if isinstance(result, cad.Axis):
                self.axes.addItem(f'{index}. {feature.name}', {'kind': 'datum_axis', 'feature_id': feature.id})
            elif isinstance(result, cad.Plane):
                self.bases.addItem(f'{index}. {feature.name}', {'kind': 'plane', 'feature_id': feature.id})
        params = self.feature.parameters
        self.surface_witnesses = {}
        refs = params.get('references', ())
        self.saved_base = refs[1] if len(refs) == 2 else None
        if refs:
            choose_reference(self.axes, refs[0], text('Saved rotation axis'))
            if len(refs) == 2:
                choose_reference(self.bases, refs[1], text('Saved base plane'))
        elif self.original is not None:
            _, planes, axes = selected_construction_references(manager, body_local_planes=True, body_local_axes=True)
            try:
                surfaces = manager.project_selection.selected_native_surfaces()
            except ValueError:
                surfaces = ()
            for display in surfaces:
                source = manager.visible_planar_surface(display.identity)
                if source is not None and source.native is display.native and source.identity in self.eligible:
                    planes.append(self.capture_surface(source))
            axes = [ref for ref in axes if ref['kind'] in AXIS_REFS]
            if len(axes) == 1:
                choose_reference(self.axes, axes[0], text('Selected rotation axis'))
            if len(planes) == 1:
                choose_reference(self.bases, planes[0], text('Selected base plane'))
        self.extent.addItem(text('Default'), 'default')
        self.extent.addItem(text('Extended'), 'extended')
        self.extent.setCurrentIndex(self.extent.findData(params.get(DISPLAY_EXTENT, 'default')))
        self.angle, self.offset = ExpressionSpinBox(), ExpressionSpinBox()
        self.angle.setRange(-360., 360.)
        self.angle.setDecimals(4)
        self.angle.setSuffix('°')
        self.offset.setRange(-1e6, 1e6)
        self.offset.setDecimals(6)
        self.offset.set_length_unit(manager.document_units)
        for key, field, value in (('angle', self.angle, 45.), ('offset', self.offset, 0.)):
            field.setKeyboardTracking(False)
            field.load_parameter(params.get(key, value), self.variables)
            field.valueChanged.connect(self.update_preview)
        form = QtWidgets.QFormLayout()
        self.pickers = {}
        for role, label, caption in (('axis', 'Rotation Axis', 'Pick Axis in Canvas'),
                                     ('base', 'Base plane', 'Pick Plane in Canvas')):
            form.addRow(text(label), self.inputs[role])
            button = QtWidgets.QPushButton(text(caption))
            button.setCheckable(True)
            button.toggled.connect(lambda enabled, key=role: self.pick_mode(key, enabled))
            form.addRow(button)
            self.pickers[role] = button
            self.inputs[role].currentIndexChanged.connect(self.update_preview)
        form.addRow(text('Angle'), self.angle)
        form.addRow(text('Offset'), self.offset)
        form.addRow(text('Resize'), self.extent)
        self.extent.currentIndexChanged.connect(self.update_preview)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.confirm = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def alive(self):
        return self.manager.parametric_graph is self.original and self.manager.plotter is self.plotter

    def capture_surface(self, source):
        reference = planar_surface_selection(source)
        self.surface_witnesses[source.identity] = source.native
        return reference

    def authored(self):
        if (axis := self.axes.currentData()) is None:
            raise ValueError('Select a rotation axis or straight edge.')
        refs = [axis]
        method = ANGLE_PLANE
        if (base := self.bases.currentData()) is not None:
            refs.append(base)
            if base.get('kind') == SURFACE_PLANE:
                method = SURFACE_ANGLE_PLANE
                if base != self.saved_base:
                    identity = base['reference']['feature_id']
                    current = self.manager.visible_planar_surface(identity)
                    if current is None or self.surface_witnesses.get(identity) is not current.native:
                        raise ValueError('The selected support surface changed or is hidden. Select it again.')
        params = {'method': method, 'references': refs, 'angle': self.angle.stored_expression() or self.angle.value(),
                  'offset': self.offset.stored_expression() or self.offset.value()}
        if self.extent.currentData() == 'extended':
            params[DISPLAY_EXTENT] = 'extended'
        feature = replace(self.feature, parameters=params)
        if feature_dependencies(feature) - self.eligible:
            raise ValueError('The selected reference cannot be used at this timeline position.')
        return feature

    def number(self, value):
        return evaluate_expression(value, self.variables) if isinstance(value, str) else float(value)

    def update_preview(self, *_):
        self.clear()
        self.plane = None
        try:
            if not self.alive():
                raise ValueError('The document changed. Open Plane at Angle again.')
            feature = self.authored()
            self.plane = build_construction('datum_plane',
                                            {k: v for k, v in feature.parameters.items() if k != DISPLAY_EXTENT},
                                            self.graph.results, self.graph.body_names, self.number)
            mesh = fitted_plane_mesh(self.graph, feature, self.plane)
            self.preview = self.manager._highlight_geometry(mesh, '#51b4de', opacity=.35)
            if self.extent.currentData() == 'extended':
                extend_datum_actor(self.preview, self.plotter.renderer, ExtentFrame.from_datum(self.plane))
            if self.picking is None and not self.angle.stored_expression():
                radius = min(50., max(2., self.plotter.camera.GetParallelScale() * .22))
                anchor = self.plane.origin + self.plane.y_dir * radius
                self.badges.add('angle', tuple(anchor), 'pattern_sweep', 0, self.drag is not None)
            self.message.clear()
        except (ValueError, KeyError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
        if self.picking is not None:
            self.message.setText(self.translate('Click a straight model edge, sketch line or construction axis.'
                                               if self.picking == 'axis' else 'Click a planar face, surface or guide plane.'))
        self.confirm.setEnabled(self.plane is not None)
        self.plotter.render()

    def pick_mode(self, key, enabled):
        if enabled:
            for role, button in self.pickers.items():
                if role != key:
                    with QtCore.QSignalBlocker(button):
                        button.setChecked(False)
            self.picking, self.drag = key, None
        elif self.picking == key:
            self.picking = None
        self.update_preview()

    def scene_reference(self, role):
        manager = self.manager
        expected = cad.Axis if role == 'axis' else cad.Plane
        candidates = {key: actor for key, actor in viewport_datum_actors(manager).items()
                      if (key[0] == 'datum' and key[1] in self.eligible
                          and isinstance(self.graph.results.get(key[1]), expected))
                      or role == 'base' and key[0] == 'origin'}
        if (key := pick_reference_actor(manager, candidates)) is not None:
            return (origin_reference(key[1]) if key[0] == 'origin'
                    else {'kind': 'datum_axis' if role == 'axis' else 'plane', 'feature_id': key[1]})
        if role == 'axis':
            from UI.model.sketch_projection_curves import projectable_sketch_curves

            candidates = {}
            for actor, (feature_id, index) in manager.sketch_curve_sources.items():
                if feature_id not in self.eligible or not actor.GetVisibility():
                    continue
                curves = projectable_sketch_curves(self.graph.results.get(feature_id))
                if 0 <= index < len(curves) and curves[index][1].geom_type == cad.GeomType.LINE:
                    candidates[(feature_id, curves[index][0])] = actor
            if (key := pick_reference_actor(manager, candidates)) is not None:
                return {'kind': 'sketch_curve', 'feature_id': key[0], 'curve': key[1]}
        planar_index = None
        if role == 'base':
            hit, _ = manager.pick_plane_support_geometry(require_unique_surface=True)
            if hit is not None and hit[0] == 'surface_plane':
                support = manager.visible_planar_surface(hit[1])
                if support is None or hit[1] not in self.eligible:
                    raise ValueError('Select an earlier visible planar surface.')
                return self.capture_surface(support)
            if hit is not None and hit[0] == 'face':
                planar_index = hit[1]
        shape, source = self.graph.latest_solid, self.graph.latest_solid_id
        if shape is None or shape is not manager.current_part or source not in self.eligible:
            raise ValueError('Choose an earlier datum or visible model edge or face.')
        index = (manager._edge_at_cursor(straight_only=True) if role == 'axis' else planar_index)
        if index is None or index < 0:
            raise ValueError('Choose an earlier datum or visible model edge or face.')
        kind = 'edge' if role == 'axis' else 'face'
        ref = {'kind': kind, 'reference': make_reference(source, shape, kind, int(index),
                                                        self.graph.body_names.get(source), body_frame=True)}
        if role == 'base':
            plane_from_selection(ref, self.graph.results, self.graph.body_names)
        return ref

    def _pointer_vector(self, axis):
        cursor = self.plotter.iren.get_event_position()
        hit = pointer_on_plane(self.plotter.renderer, cursor, tuple(axis.position), tuple(axis.direction))
        return None if hit is None else cad.Vector(tuple(hit)) - axis.position

    def scene_click(self):
        if not self.alive():
            return False
        if self.picking is not None:
            role = self.picking
            try:
                ref = self.scene_reference(role)
                choose_reference(self.inputs[role], ref, self.translate('Picked rotation axis' if role == 'axis'
                                                                       else 'Picked planar support'))
                self.pickers[role].setChecked(False)
                return True
            except (ValueError, RuntimeError, IndexError) as exc:
                self.message.setText(self.translate(str(exc)))
                return False
        if self.plane is None or self.badges.hit(self.plotter.iren.get_event_position()) != 'angle':
            return False
        try:
            axis = axis_from_selection(self.axes.currentData(), self.graph.results, self.graph.body_names)
            start = self._pointer_vector(axis)
            if start is None or start.length <= 1e-8:
                raise ValueError('Orbit so the rotation is visible, or enter the angle.')
            self.drag = axis, start, self.angle.value()
            self.badges.style('angle', selected=True)
            self.plotter.render()
            return True
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return False

    def scene_move(self):
        if self.drag is not None:
            axis, start, angle = self.drag
            target = self._pointer_vector(axis)
            if target is not None and target.length > 1e-8:
                delta = math.degrees(math.atan2(start.cross(target).dot(axis.direction), start.dot(target)))
                self.angle.setValue((angle + delta + 180.) % 360. - 180.)

    def scene_release(self):
        if self.drag is not None:
            self.scene_move()
            self.drag = None
            self.badges.style('angle')
            self.plotter.render()

    def accept(self):
        if not self.alive():
            return
        for field in (self.angle, self.offset):
            if not field.hasAcceptableInput():
                field.setFocus()
                return
            field.interpretText()
        try:
            self.feature = self.authored()
            self.candidate = (self.graph.replacing(self.feature) if self.editing else
                              self.graph.inserting(len(self.graph.features), [self.feature]))
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return
        super().accept()

    def clear(self):
        self.badges.close()
        if self.preview is not None:
            forget_datum_actor(self.preview)
            self.manager.highlight_renderer.RemoveActor(self.preview)
            self.preview = None
