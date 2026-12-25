"""Fixed CAD panel for an editable cylindrical or conical tangent plane."""
from dataclasses import replace
import math

import build123d as cad
import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.construction_pick import choose_reference, pick_construction_point
from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.move_plane_handle import pointer_on_plane
from UI.model.construction_display import DISPLAY_EXTENT, ExtentFrame, extend_datum_actor, forget_datum_actor
from UI.model.construction_size import fitted_plane_mesh
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.native_tangent_plane import (
    SurfaceFrame, TANGENT_CAD_FACE, TANGENT_FACE_TYPES, build_native_tangent_plane,
)
from UI.model.sketch_constraint_badges import ConstraintBadges
from UI.model.surface_construction_axis import (
    SURFACE_CURVED_FACE, SURFACE_TANGENT_PLANE, curved_surface_selection, resolve_curved_surface,
)


class TangentPlaneDialog(QtWidgets.QDialog):
    def __init__(self, manager, parent=None, *, editing=None, translate=None):
        super().__init__(parent)
        self.manager, self.plotter, self.editing = manager, manager.plotter, editing
        self.original = self.graph = manager.parametric_graph
        self.translate = translate or (lambda value: value)
        text = self.translate
        self.feature = editing or Feature.create('Tangent Plane', 'datum_plane', {})
        self.setWindowTitle(text('Edit Tangent Plane' if editing else 'Tangent Plane'))
        self.preview = self.candidate = self.plane = self.picking = self.drag = None
        self.badges = ConstraintBadges(self.plotter)
        features = self.graph.features
        boundary = next((i for i, feature in enumerate(features) if feature.id == self.feature.id), len(features))
        self.eligible = {feature.id for feature in features[:boundary] if feature.id in self.graph.results}
        self.variables = self.graph.values_for(editing.id) if editing else self.graph.values_for()
        params = self.feature.parameters
        refs = params.get('references', ())
        self.face_ref = self.saved_face = refs[0] if refs else None
        self.surface_witness = None
        if not refs:
            indices = set(manager.selected_face_ids or ({manager.selected_face_id} if manager.selected_face_id >= 0 else ()))
            selected = []
            if len(indices) == 1:
                try:
                    selected.append(self.solid_face_ref(indices.pop()))
                except ValueError:
                    pass
            try:
                displays = manager.project_selection.selected_native_surfaces()
            except ValueError:
                displays = ()
            for display in displays:
                if (source := self.visible_curved_source(display.identity)) is not None and source.native is display.native:
                    selected.append(curved_surface_selection(source, TANGENT_FACE_TYPES))
            if len(selected) == 1:
                self.face_ref = selected[0]
                if self.face_ref['kind'] == SURFACE_CURVED_FACE:
                    self.surface_witness = self.visible_curved_source(self.face_ref['reference']['feature_id']).native
        self.mode, self.branch, self.target, self.resize_display = (QtWidgets.QComboBox() for _ in range(4))
        self.mode.addItem(text('Angle'), 'angle')
        self.mode.addItem(text('Through Point'), 'point')
        self.mode.setCurrentIndex(self.mode.findData(params.get('extent', 'angle')))
        self.branch.addItem(text('Positive branch'), 'positive')
        self.branch.addItem(text('Negative branch'), 'negative')
        self.branch.setCurrentIndex(self.branch.findData(params.get('branch', 'positive')))
        self.resize_display.addItem(text('Default'), 'default')
        self.resize_display.addItem(text('Extended'), 'extended')
        self.resize_display.setCurrentIndex(self.resize_display.findData(params.get(DISPLAY_EXTENT, 'default')))
        self.target.addItem(text('Select a point…'), None)
        for index, feature in enumerate(features[:boundary], 1):
            if feature.kind == 'datum_point' and feature.id in self.eligible:
                self.target.addItem(f'{index}. {feature.name}', {'kind': 'datum_point', 'feature_id': feature.id})
        if len(refs) == 2:
            choose_reference(self.target, refs[1], text('Saved reference point'))
        self.face_label = QtWidgets.QLabel()
        self.face_label.setTextFormat(QtCore.Qt.PlainText)
        self.pick_face = QtWidgets.QPushButton(text('Pick Tangent Face'))
        self.pick_target = QtWidgets.QPushButton(text('Pick Point in Canvas'))
        self.pickers = {'face': self.pick_face, 'target': self.pick_target}
        for role, button in self.pickers.items():
            button.setCheckable(True)
            button.toggled.connect(lambda active, role=role: self.pick_mode(role, active))
        self.angle, self.offset = ExpressionSpinBox(), ExpressionSpinBox()
        self.angle.setRange(-360., 360.)
        self.angle.setDecimals(4)
        self.angle.setSuffix('°')
        self.offset.setRange(-1e6, 1e6)
        self.offset.setDecimals(6)
        self.offset.set_length_unit(manager.document_units)
        for key, field in (('angle', self.angle), ('offset', self.offset)):
            field.setKeyboardTracking(False)
            field.load_parameter(params.get(key, 0.), self.variables)
            field.valueChanged.connect(self.update_preview)
        self.form = QtWidgets.QFormLayout()
        self.form.addRow(text('Support face'), self.face_label)
        self.form.addRow(self.pick_face)
        self.form.addRow(text('Extent'), self.mode)
        self.form.addRow(text('Angle'), self.angle)
        self.form.addRow(text('Offset'), self.offset)
        self.form.addRow(text('Tangent reference point'), self.target)
        self.form.addRow(self.pick_target)
        self.form.addRow(text('Tangent branch'), self.branch)
        self.form.addRow(text('Resize'), self.resize_display)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(self.form)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.confirm = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.mode.currentIndexChanged.connect(self.change_mode)
        for combo in (self.target, self.branch, self.resize_display):
            combo.currentIndexChanged.connect(self.update_preview)

    def alive(self):
        return self.manager.parametric_graph is self.original and self.manager.plotter is self.plotter

    def solid_face_ref(self, index):
        shape, source = self.graph.latest_solid, self.graph.latest_solid_id
        if shape is None or shape is not self.manager.current_part or source not in self.eligible:
            raise ValueError('Select an earlier cylindrical or conical face.')
        faces = shape.faces()
        if not 0 <= index < len(faces) or faces[index].geom_type not in TANGENT_FACE_TYPES:
            raise ValueError('Select one cylindrical or conical face for Tangent Plane.')
        return {'kind': 'face', 'reference': make_reference(source, shape, 'face', index,
                                                          self.graph.body_names.get(source), body_frame=True)}

    def visible_curved_source(self, identity):
        return next((source for source in self.manager.visible_independent_surface_sources()
                     if source.identity == identity and identity in self.eligible
                     and source.native.face.geom_type in TANGENT_FACE_TYPES), None)

    def pick_support(self):
        hit, _ = self.manager.pick_plane_support_geometry(require_unique_surface=True)
        if hit is not None and hit[0] == 'surface_plane':
            source = self.visible_curved_source(hit[1])
            if source is not None:
                self.surface_witness = source.native
                return curved_surface_selection(source, TANGENT_FACE_TYPES)
        elif hit is not None and hit[0] == 'face':
            return self.solid_face_ref(hit[1])
        raise ValueError('Select one cylindrical or conical face for Tangent Plane.')

    def source_face(self):
        if self.face_ref is None:
            raise ValueError('Select one cylindrical or conical face for Tangent Plane.')
        ref = self.face_ref['reference']
        source = ref['feature_id']
        if self.face_ref['kind'] == SURFACE_CURVED_FACE:
            return resolve_curved_surface(self.face_ref, self.graph.results, TANGENT_FACE_TYPES), source
        shape = self.graph.results.get(source)
        if shape is None:
            raise ValueError('The selected tangent face is unavailable.')
        index = resolve_reference(ref, shape, source, body_names=self.graph.body_names.get(source))
        return shape.faces()[index], source

    def authored(self):
        if self.face_ref is None:
            raise ValueError('Select one cylindrical or conical face for Tangent Plane.')
        mode = self.mode.currentData()
        refs = [self.face_ref]
        independent = self.face_ref['kind'] == SURFACE_CURVED_FACE
        if independent and self.face_ref != self.saved_face:
            source = self.visible_curved_source(self.face_ref['reference']['feature_id'])
            if source is None or source.native is not self.surface_witness:
                raise ValueError('The selected support surface changed or is hidden. Select it again.')
        params = {'method': SURFACE_TANGENT_PLANE if independent else TANGENT_CAD_FACE, 'references': refs, 'extent': mode}
        if mode == 'angle':
            params.update(angle=self.angle.stored_expression() or self.angle.value(),
                          offset=self.offset.stored_expression() or self.offset.value())
        else:
            if self.target.currentData() is None:
                raise ValueError('Select a sketch point, construction point or model vertex.')
            refs.append(self.target.currentData())
            params['branch'] = self.branch.currentData()
        if self.resize_display.currentData() == 'extended':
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
        by_point = self.mode.currentData() == 'point'
        for field in (self.target, self.branch, self.pick_target):
            self.form.setRowVisible(field, by_point)
        for field in (self.angle, self.offset):
            self.form.setRowVisible(field, not by_point)
        self.face_label.setText(self.translate('No selected support') if self.face_ref is None
                                else self.graph.feature_name(self.face_ref['reference']['feature_id']) or '—')
        try:
            if not self.alive():
                raise ValueError('The document changed. Open the tangent plane again.')
            feature = self.authored()
            params = {key: value for key, value in feature.parameters.items() if key != DISPLAY_EXTENT}
            self.plane = build_native_tangent_plane('datum_plane', params, self.graph.results,
                                                    self.graph.body_names, self.number)
            self.preview = self.manager._highlight_geometry(fitted_plane_mesh(self.graph, feature, self.plane),
                                                             '#51b4de', opacity=.35)
            if self.resize_display.currentData() == 'extended':
                extend_datum_actor(self.preview, self.plotter.renderer, ExtentFrame.from_datum(self.plane))
            if not by_point and self.picking is None and not self.angle.stored_expression():
                self.badges.add('angle', tuple(self.plane.origin), 'pattern_sweep', 0, self.drag is not None)
            self.message.clear()
        except (ValueError, KeyError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
        if self.picking is not None:
            self.message.setText(self.translate('Click one cylindrical or conical face.' if self.picking == 'face'
                                               else 'Click a visible named point or model vertex.'))
        self.confirm.setEnabled(self.plane is not None)
        self.plotter.render()

    def change_mode(self, *_):
        with QtCore.QSignalBlocker(self.pick_target), QtCore.QSignalBlocker(self.pick_face):
            self.pick_target.setChecked(False)
            self.pick_face.setChecked(False)
        self.picking, self.drag = None, None
        self.update_preview()

    def pick_mode(self, role, enabled):
        if enabled:
            for name, button in self.pickers.items():
                if name != role:
                    with QtCore.QSignalBlocker(button):
                        button.setChecked(False)
            self.picking, self.drag = role, None
        elif self.picking == role:
            self.picking = None
        self.update_preview()

    def _pointer_vector(self, surface, station):
        cursor = self.plotter.iren.get_event_position()
        cross_section = surface.center + surface.z_axis * station
        position = pointer_on_plane(self.plotter.renderer, cursor, tuple(cross_section), tuple(surface.z_axis))
        return None if position is None else cad.Vector(tuple(position)) - cross_section

    def scene_click(self):
        if not self.alive():
            return False
        if self.picking is not None:
            role = self.picking
            try:
                if role == 'face':
                    self.face_ref = self.pick_support()
                else:
                    ref = pick_construction_point(self.manager, self.graph, self.eligible)
                    choose_reference(self.target, ref, self.translate('Picked reference point'))
                self.pickers[role].setChecked(False)
                return True
            except (ValueError, RuntimeError, IndexError) as exc:
                self.message.setText(self.translate(str(exc)))
                return False
        if self.plane is None or self.badges.hit(self.plotter.iren.get_event_position()) != 'angle':
            return False
        try:
            face, _ = self.source_face()
            surface = SurfaceFrame.from_face(face)
            height = (self.plane.origin - surface.center).dot(surface.z_axis)
            start = self._pointer_vector(surface, height)
            if start is None or start.length <= 1e-8:
                raise ValueError('Orbit so the rotation is visible, or enter the angle.')
            self.drag = surface, height, start, self.angle.value()
            self.badges.style('angle', selected=True)
            self.plotter.render()
            return True
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return False

    def scene_move(self):
        if self.drag is not None:
            surface, height, start, angle = self.drag
            target = self._pointer_vector(surface, height)
            if target is not None and target.length > 1e-8:
                delta = math.degrees(math.atan2(start.cross(target).dot(surface.z_axis), start.dot(target)))
                value = (angle + delta + 180.) % 360. - 180.
                self.angle.setValue(value)

    def scene_release(self):
        if self.drag is not None:
            self.scene_move()
            self.drag = None
            self.badges.style('angle')
            self.plotter.render()

    def accept(self):
        if not self.alive():
            return
        if self.mode.currentData() == 'angle':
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
