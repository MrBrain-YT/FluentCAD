"""Native placement/edit panel for a reusable local user coordinate system."""
from dataclasses import replace
import math

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.construction_pick import (
    choose_reference, pick_construction_point, pick_reference_actor, viewport_datum_actors,
)
from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.construction_geometry import selected_construction_references
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.sketch_constraint_badges import ConstraintBadges
from UI.model.user_coordinate_system import USER_FRAME, alignment_direction, build_user_frame


FRAME_COLORS = ('#e44e48', '#35ad5c', '#4688ef')


class UserCoordinateSystemDialog(QtWidgets.QDialog):
    def __init__(self, manager, parent=None, *, editing=None, translate=None):
        super().__init__(parent)
        self.manager, self.plotter, self.editing = manager, manager.plotter, editing
        self.original = manager.parametric_graph
        self.graph = self.original if self.original is not None else FeatureGraph()
        self.translate = translate or (lambda value: value)
        text = self.translate
        self.feature = editing or Feature.create('User Coordinate System', 'datum_plane', {})
        self.setWindowTitle(text('Edit User Coordinate System' if editing else 'User Coordinate System'))
        self.frame = self.candidate = self.picking = self.drag = None
        self.preview = []
        self.badges = ConstraintBadges(self.plotter)
        features = self.graph.features
        boundary = next((i for i, feature in enumerate(features) if feature.id == self.feature.id), len(features))
        self.eligible = {feature.id for feature in features[:boundary] if feature.id in self.graph.results}
        self.variables = self.graph.values_for(editing.id) if editing else self.graph.values_for()
        self.origin, self.x_direction, self.z_direction = (QtWidgets.QComboBox() for _ in range(3))
        self.inputs = {'origin': self.origin, 'z': self.z_direction, 'x': self.x_direction}
        self.pickers = {}
        self.origin.addItem(text('World Origin'), {'kind': 'coordinates', 'point': [0., 0., 0.]})
        for direction in (self.x_direction, self.z_direction):
            direction.addItem(text('Automatic alignment'), None)
        for index, feature in enumerate(features[:boundary], 1):
            result = self.graph.results.get(feature.id)
            label = f'{index}. {feature.name}'
            if isinstance(result, cad.Vector) and feature.kind == 'datum_point':
                self.origin.addItem(label, {'kind': 'datum_point', 'feature_id': feature.id})
            elif isinstance(result, (cad.Plane, cad.Axis)):
                kind = 'plane' if isinstance(result, cad.Plane) else 'datum_axis'
                for direction in (self.x_direction, self.z_direction):
                    direction.addItem(label, {'kind': kind, 'feature_id': feature.id})
        params = self.feature.parameters
        if refs := params.get('references'):
            choose_reference(self.origin, refs[0], text('Saved reference point'))
            for source in refs[1:]:
                ref = {key: value for key, value in source.items() if key != 'align'}
                choose_reference(self.inputs[source['align']], ref, text('Saved axis alignment'))
        elif self.original is not None:
            points, planes, axes = selected_construction_references(manager, body_local_planes=True,
                                                                     body_local_vertices=True, body_local_axes=True)
            if len(points) == 1:
                choose_reference(self.origin, points[0], text('Selected reference point'))
            if len(planes) == 1:
                choose_reference(self.z_direction, planes[0], text('Selected axis alignment'))
            if len(axes) == 1:
                choose_reference(self.x_direction, axes[0], text('Selected axis alignment'))
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        for key, label in (('origin', 'Snap Point'), ('z', 'Z Axis Alignment'), ('x', 'X Axis Alignment')):
            form.addRow(text(label), self.inputs[key])
            button = QtWidgets.QPushButton(text('Pick Point in Canvas' if key == 'origin' else 'Pick Alignment in Canvas'))
            self.pickers[key] = button
            button.setCheckable(True)
            form.addRow(button)
            button.toggled.connect(lambda enabled, role=key: self.pick_mode(role, enabled))
        self.angles = self._fields(form, 'Angle {axis}', params.get('angles', (0., 0., 0.)), .0)
        self.offsets = self._fields(form, 'Offset {axis}', params.get('offsets', (0., 0., 0.)), 1.)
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
        for box in self.inputs.values():
            box.currentIndexChanged.connect(self.update_preview)

    def _fields(self, form, label, values, distance):
        fields = []
        for axis, value in zip('XYZ', values, strict=True):
            field = ExpressionSpinBox()
            field.setRange(-1e6 if distance else -360., 1e6 if distance else 360.)
            field.setDecimals(6 if distance else 3)
            field.setSingleStep(1.)
            field.setKeyboardTracking(False)
            if distance:
                field.set_length_unit(self.manager.document_units)
            else:
                field.setSuffix('°')
            field.load_parameter(value, self.variables)
            field.valueChanged.connect(self.update_preview)
            form.addRow(self.translate(label).format(axis=axis), field)
            fields.append(field)
        return tuple(fields)

    def alive(self):
        return self.manager.parametric_graph is self.original and self.manager.plotter is self.plotter

    def authored(self):
        refs = [self.origin.currentData()]
        for key in ('x', 'z'):
            if (ref := self.inputs[key].currentData()) is not None:
                refs.append({**ref, 'align': key})
        params = {'method': USER_FRAME, 'references': refs}
        for label in ('angles', 'offsets'):
            params[label] = [field.stored_expression() or field.value() for field in getattr(self, label)]
        feature = replace(self.feature, parameters=params)
        if feature_dependencies(feature) - self.eligible:
            raise ValueError('The selected reference cannot be used at this timeline position.')
        return feature

    def number(self, value):
        return evaluate_expression(value, self.variables) if isinstance(value, str) else float(value)

    def update_preview(self, *_):
        self.clear()
        self.frame = None
        try:
            if not self.alive():
                raise ValueError('The document changed. Open the coordinate system again.')
            self.frame = build_user_frame('datum_plane', self.authored().parameters,
                                          self.graph.results, self.graph.body_names, self.number)
            length = min(40., max(1., self.plotter.camera.GetParallelScale() * .22))
            origin, axes = self.frame.origin, (self.frame.x_dir, self.frame.y_dir, self.frame.z_dir)
            for i, (axis, color) in enumerate(zip(axes, FRAME_COLORS, strict=True)):
                end = origin + axis * length
                self.preview.append(self.manager._highlight_geometry(pv.Line(tuple(origin), tuple(end)), color, width=3))
                if self.picking is None and not self.offsets[i].stored_expression():
                    self.badges.add(i, tuple(end), ('move_axis_x', 'move_axis_y', 'offset')[i], 0,
                                    self.drag is not None and self.drag[0] == i)
            self.message.clear()
        except (ValueError, KeyError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
        if self.picking is not None:
            self.message.setText(self.translate('Click a visible named point or model vertex.' if self.picking == 'origin'
                                               else 'Click an earlier straight edge, face or construction datum.'))
        self.confirm.setEnabled(self.frame is not None)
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

    def pick_direction(self):
        manager = self.manager
        datums = {key[1]: actor for key, actor in viewport_datum_actors(manager).items()
                  if key[0] == 'datum' and key[1] in self.eligible
                  and isinstance(self.graph.results.get(key[1]), (cad.Plane, cad.Axis))}
        if (feature := pick_reference_actor(manager, datums)) is not None:
            kind = 'plane' if isinstance(self.graph.results[feature], cad.Plane) else 'datum_axis'
            return {'kind': kind, 'feature_id': feature}
        source, shape = self.graph.latest_solid_id, self.graph.latest_solid
        if shape is None or shape is not manager.current_part or source not in self.eligible:
            raise ValueError('Choose an earlier datum or visible model edge or face.')
        index = manager._edge_at_cursor(straight_only=True)
        kind = 'edge'
        if index is None:
            index, _ = manager._get_face_under_mouse()
            kind = 'face'
        if index is None or index < 0:
            raise ValueError('Choose an earlier datum or visible model edge or face.')
        ref = {'kind': kind, 'reference': make_reference(source, shape, kind, int(index),
                                                        self.graph.body_names.get(source), body_frame=True)}
        alignment_direction(ref, self.graph.results, self.graph.body_names)
        return ref

    def display(self, point):
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(*point, 1.)
        renderer.WorldToDisplay()
        return np.asarray(renderer.GetDisplayPoint()[:2], dtype=float)

    def scene_click(self):
        if not self.alive():
            return False
        if self.picking is not None:
            role = self.picking
            try:
                ref = (pick_construction_point(self.manager, self.graph, self.eligible)
                       if role == 'origin' else self.pick_direction())
                choose_reference(self.inputs[role], ref, self.translate('Picked reference point' if role == 'origin'
                                                                       else 'Picked axis alignment'))
                self.pickers[role].setChecked(False)
                return True
            except (ValueError, RuntimeError, IndexError) as exc:
                self.message.setText(self.translate(str(exc)))
                return False
        if self.frame is None:
            return False
        cursor = np.asarray(self.plotter.iren.get_event_position(), dtype=float)
        slot = self.badges.hit(cursor)
        if slot is None:
            return False
        origin = self.frame.origin
        axis = (self.frame.x_dir, self.frame.y_dir, self.frame.z_dir)[slot]
        delta = self.display(origin + axis) - self.display(origin)
        if not np.isfinite(delta).all() or np.linalg.norm(delta) < .15:
            self.message.setText(self.translate('Orbit to see the normal handle or enter the distance.'))
            return False
        self.drag = slot, cursor, delta, self.offsets[slot].value()
        self.badges.style(slot, selected=True)
        self.plotter.render()
        return True

    def scene_move(self):
        if self.drag is not None:
            slot, start, delta, value = self.drag
            cursor = np.asarray(self.plotter.iren.get_event_position(), dtype=float)
            offset = value + float((cursor - start) @ delta / (delta @ delta))
            if math.isfinite(offset):
                self.offsets[slot].setValue(offset)

    def scene_release(self):
        if self.drag is not None:
            self.scene_move()
            slot = self.drag[0]
            self.drag = None
            self.badges.style(slot)
            self.plotter.render()

    def accept(self):
        if not self.alive():
            return
        for field in (*self.angles, *self.offsets):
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
        for actor in self.preview:
            self.manager.highlight_renderer.RemoveActor(actor)
        self.preview.clear()
