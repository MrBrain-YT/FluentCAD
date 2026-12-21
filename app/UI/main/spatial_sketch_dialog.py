"""Draw and edit a spatial path in the viewport."""
from dataclasses import replace
from copy import deepcopy
from uuid import uuid4

import numpy as np
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.sketch_preview import SketchPreview
from UI.model.spatial_sketch import spatial_point
from UI.model.spatial_constraints import ARITY, DIMENSIONS


class SpatialSketchDialog(QtWidgets.QDialog):
    kind = 'spatial_sketch'

    def __init__(self, manager, parent=None, *, feature=None):
        super().__init__(parent)
        self.manager = manager
        self.graph = manager.parametric_graph
        self.feature = feature
        self.setWindowTitle('Edit 3D Sketch' if feature is not None else '3D Sketch')
        saved = deepcopy(feature.parameters) if feature is not None else {}
        self.groups = saved.get('groups', [{'id': '', 'curve': saved.get('curve', 'line'), 'points': saved.get('points', [])}])
        for group in self.groups:
            group.setdefault('curve', 'line')
            group.setdefault('point_ids', [f'{group.get("id", "")}P{i + 1}' for i in range(len(group['points']))])
        self.constraints = saved.get('constraints', [])
        self.selected_points = []
        self.picking_constraint = False
        self.positions = {}
        self.previews = []
        self.pointer = SketchPreview(manager.plotter, 'spatial_sketch_cursor')
        self.points_preview = SketchPreview(manager.plotter, 'spatial_sketch_points', point=True, color='#57cbe3')
        self.selection_preview = SketchPreview(manager.plotter, 'spatial_sketch_selected', point=True)
        self.candidate = None
        self.result_shape = None
        self.sketch_id = None
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.curve = QtWidgets.QComboBox()
        self.curve.addItem('Line chain', 'line')
        self.curve.addItem('Fit spline', 'fit_spline')
        self.curve.addItem('Three-point arc', 'arc')
        self.group = QtWidgets.QComboBox()
        self.group.addItems([f'Curve {i + 1}' for i in range(len(self.groups))])
        self.curve.setCurrentIndex(self.curve.findData(self.groups[0]['curve']))
        form.addRow('Active curve', self.group)
        form.addRow('Curve', self.curve)
        self.plane = QtWidgets.QComboBox()
        for label, direction in [('XY', 2), ('XZ', 1), ('YZ', 0)]:
            self.plane.addItem(label, direction)
        form.addRow('Drawing plane', self.plane)
        self.coordinates = []
        for axis in 'XYZ':
            field = ExpressionSpinBox()
            field.setRange(-1e6, 1e6)
            field.setDecimals(4)
            field.set_length_unit(manager.document_units)
            self.coordinates.append(field)
            form.addRow(axis, field)
        layout.addLayout(form)
        groups = QtWidgets.QHBoxLayout()
        for label, callback in [('New curve', self.add_group), ('Remove curve', self.remove_group)]:
            button = QtWidgets.QPushButton(label)
            button.clicked.connect(callback)
            groups.addWidget(button)
        layout.addLayout(groups)
        self.point_list = QtWidgets.QListWidget()
        self.point_list.setMaximumHeight(110)
        self.point_list.currentRowChanged.connect(self.load_point)
        layout.addWidget(self.point_list)
        buttons = QtWidgets.QHBoxLayout()
        for title, command in [('Add', self.add_point), ('Update', self.update_point), ('Remove', self.remove_point)]:
            button = QtWidgets.QPushButton(title)
            button.clicked.connect(command)
            buttons.addWidget(button)
        layout.addLayout(buttons)
        constraint_form = QtWidgets.QFormLayout()
        self.relation = QtWidgets.QComboBox()
        for label, kind in (('Distance', 'distance'), ('X distance', 'x_distance'), ('Y distance', 'y_distance'),
                            ('Z distance', 'z_distance'), ('Coincident', 'coincident'), ('Fixed point', 'fixed'),
                            ('Along X', 'along_x'), ('Along Y', 'along_y'), ('Along Z', 'along_z'),
                            ('Parallel', 'parallel'), ('Perpendicular', 'perpendicular'), ('Angle', 'angle')):
            self.relation.addItem(label, kind)
        constraint_form.addRow('Dimension / constraint', self.relation)
        self.relation_value = ExpressionSpinBox()
        self.relation_value.setRange(-1.e6, 1.e6)
        self.relation_value.setDecimals(4)
        self.relation_value.setValue(10.)
        self.relation_value.variables = (self.graph.values_for(feature.id if feature else None) if self.graph else {})
        self.reference = QtWidgets.QCheckBox('Reference dimension')
        constraint_form.addRow('Value', self.relation_value)
        constraint_form.addRow(self.reference)
        self.relation.currentIndexChanged.connect(self.relation_changed)
        self.reference.toggled.connect(self.relation_changed)
        self.constraint_pick = QtWidgets.QPushButton('Pick points in scene')
        self.constraint_pick.clicked.connect(self.toggle_constraint_pick)
        constraint_form.addRow(self.constraint_pick)
        layout.addLayout(constraint_form)
        self.constraint_list = QtWidgets.QListWidget()
        self.constraint_list.setMaximumHeight(80)
        self.constraint_list.itemClicked.connect(self.load_constraint)
        layout.addWidget(self.constraint_list)
        constraint_buttons = QtWidgets.QHBoxLayout()
        for label, action in [('Add', self.add_constraint), ('Update', self.update_constraint), ('Remove', self.remove_constraint)]:
            button = QtWidgets.QPushButton(label)
            button.clicked.connect(action)
            constraint_buttons.addWidget(button)
        layout.addLayout(constraint_buttons)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.curve.currentIndexChanged.connect(self.change_curve)
        self.group.currentIndexChanged.connect(self.change_group)
        self.finished.connect(self.cleanup)
        self.observer = self.manager.plotter.iren.add_observer('MouseMoveEvent', self.pointer_moved)
        self.relation_changed()
        self.refresh_points()

    def cleanup(self):
        self.manager.plotter.iren.remove_observer(self.observer)
        self.pointer.close()
        self.points_preview.close()
        self.selection_preview.close()
        for preview in self.previews:
            preview.close()

    @property
    def points(self):
        return self.groups[self.group.currentIndex()]['points']

    def space_point(self, point):
        results, names = (self.graph.results, self.graph.body_names) if self.graph else ({}, {})
        variables = self.relation_value.variables
        return spatial_point(point, lambda value: evaluate_expression(value, variables) if isinstance(value, str) else float(value),
                             results, names)

    def change_curve(self):
        self.groups[self.group.currentIndex()]['curve'] = self.curve.currentData()
        self.update_preview()

    def change_group(self):
        with QtCore.QSignalBlocker(self.curve):
            self.curve.setCurrentIndex(self.curve.findData(self.groups[self.group.currentIndex()]['curve']))
        self.refresh_points()

    def add_group(self):
        self.groups.append({'id': f'G{uuid4().hex[:8]}.', 'curve': 'line', 'points': [], 'point_ids': []})
        self.group.addItem(f'Curve {len(self.groups)}')
        self.group.setCurrentIndex(len(self.groups) - 1)

    def remove_group(self):
        index = self.group.currentIndex()
        self.remove_point_relations(self.groups[index]['point_ids'])
        if len(self.groups) <= 1:
            self.points.clear()
            self.groups[index]['point_ids'].clear()
            self.refresh_points()
            return
        self.groups.pop(index)
        with QtCore.QSignalBlocker(self.group):
            self.group.clear()
            self.group.addItems([f'Curve {i + 1}' for i in range(len(self.groups))])
            self.group.setCurrentIndex(min(index, len(self.groups) - 1))
        self.change_group()

    def load_point(self, row):
        if 0 <= row < len(self.points):
            point_id = self.groups[self.group.currentIndex()]['point_ids'][row]
            position = self.positions.get(point_id, self.space_point(self.points[row]))
            for field, value in zip(self.coordinates, position):
                field.setValue(value)

    def refresh_points(self):
        self.update_preview()

    def refresh_point_labels(self):
        row = self.point_list.currentRow()
        names = self.groups[self.group.currentIndex()]['point_ids']
        positions = [self.positions[name] if name in self.positions else self.space_point(point)
                     for name, point in zip(names, self.points)]
        with QtCore.QSignalBlocker(self.point_list):
            self.point_list.clear()
            self.point_list.addItems([f'{index + 1}. ' + ', '.join(
                field.textFromValue(value) for field, value in zip(self.coordinates, positions[index]))
                + (' · Linked vertex' if isinstance(point, dict) else '')
                for index, point in enumerate(self.points)])
            self.point_list.setCurrentRow(min(row, len(self.points) - 1))

    def add_point(self):
        self.append_point([field.value() for field in self.coordinates])

    def append_point(self, point):
        self.points.append(point)
        self.groups[self.group.currentIndex()]['point_ids'].append(f'P{uuid4().hex}')
        self.refresh_points()

    def update_point(self):
        row = self.point_list.currentRow()
        if 0 <= row < len(self.points):
            self.points[row] = [field.value() for field in self.coordinates]
            self.refresh_points()

    def remove_point(self):
        row = self.point_list.currentRow()
        if 0 <= row < len(self.points):
            self.points.pop(row)
            point_id = self.groups[self.group.currentIndex()]['point_ids'].pop(row)
            self.remove_point_relations([point_id])
            self.refresh_points()

    def remove_point_relations(self, points):
        self.constraints = [item for item in self.constraints if not set(points).intersection(item['points'])]
        self.selected_points = [point for point in self.selected_points if point not in points]

    def relation_changed(self):
        kind = self.relation.currentData()
        self.reference.setVisible(kind in DIMENSIONS)
        self.relation_value.setEnabled(kind in DIMENSIONS and not self.reference.isChecked())
        self.relation_value.set_length_unit('mm' if kind == 'angle' else self.manager.document_units)
        if kind == 'angle':
            self.relation_value.setSuffix('°')
        self.show_selected_points()

    def toggle_constraint_pick(self):
        self.picking_constraint = not self.picking_constraint
        if self.picking_constraint:
            self.selected_points.clear()
            self.pointer.update(None, render=False)
        self.show_selected_points()

    def show_selected_points(self):
        needed = ARITY[self.relation.currentData()]
        self.constraint_pick.setToolTip('Pick the endpoints of both segments, or three points with the shared vertex in the middle.'
                                       if needed == 4 else 'Pick the points directly in the scene.')
        self.constraint_pick.setText(f'Done · {len(self.selected_points)}/{needed}' if self.picking_constraint
                                    else f'Pick points in scene · {len(self.selected_points)}/{needed}')
        points = [self.positions[key] for key in self.selected_points if key in self.positions]
        self.selection_preview.update(points or None)

    def _constraint_record(self):
        kind = self.relation.currentData()
        points = self.selected_points.copy()
        if ARITY[kind] == 4 and len(points) == 3:
            points.insert(2, points[1])
        if len(points) != ARITY[kind]:
            self.message.setText(f'Pick {ARITY[kind]} points for this dimension or constraint.')
            return None
        record = {'kind': kind, 'points': points}
        if kind == 'fixed':
            record['value'] = [float(value) for value in self.positions[points[0]]]
        elif kind in DIMENSIONS:
            if self.reference.isChecked():
                record['driven'] = True
            elif self.relation_value.hasAcceptableInput():
                self.relation_value.interpretText()
                record['value'] = self.relation_value.stored_expression() or self.relation_value.value()
            else:
                self.message.setText('Enter a valid dimension value.')
                return None
        return record

    def add_constraint(self):
        if record := self._constraint_record():
            self.constraints.append(record)
            self.picking_constraint = False
            self.update_preview()

    def update_constraint(self):
        row = self.constraint_list.currentRow()
        if row >= 0 and (record := self._constraint_record()):
            self.constraints[row] = record
            self.picking_constraint = False
            self.update_preview()

    def remove_constraint(self):
        row = self.constraint_list.currentRow()
        if row >= 0:
            self.constraints.pop(row)
            self.update_preview()

    def load_constraint(self):
        row = self.constraint_list.currentRow()
        if row < 0:
            return
        constraint = self.constraints[row]
        self.relation.setCurrentIndex(self.relation.findData(constraint['kind']))
        self.reference.setChecked(constraint.get('driven', False))
        if constraint['kind'] in DIMENSIONS and 'value' in constraint:
            self.relation_value.load_parameter(constraint['value'], self.relation_value.variables)
        self.selected_points = list(constraint['points'])
        self.show_selected_points()

    def cursor_point(self, *, associative=False):
        manager = self.manager
        if manager.current_part is not None:
            face, _ = manager._get_face_under_mouse()
            if face >= 0 and (vertex := manager._vertex_on_face(face)) is not None:
                if associative and self.graph and self.graph.latest_solid_id is not None:
                    vertices = list(manager.current_part.vertices())
                    indices = [i for i, point in enumerate(vertices) if np.linalg.norm(np.asarray(vertex) - tuple(point.center())) <= 1e-8]
                    source_id = self.graph.latest_solid_id
                    if self.feature is not None:
                        earlier = [item.id for item in self.graph.features]
                        if earlier.index(source_id) >= earlier.index(self.feature.id):
                            return np.asarray(vertex)
                    if len(indices) == 1:
                        return make_reference(source_id, manager.current_part, 'vertex', indices[0],
                                              self.graph.body_names.get(source_id))
                return np.asarray(vertex)
        x, y = manager.plotter.iren.get_event_position()
        renderer = manager.plotter.renderer
        positions = []
        for depth in (0., 1.):
            renderer.SetDisplayPoint(x, y, depth)
            renderer.DisplayToWorld()
            w = renderer.GetWorldPoint()
            if abs(w[3]) < 1e-10:
                return None
            positions.append(np.asarray(w[:3]) / w[3])
        near, far = positions
        axis = self.plane.currentData()
        direction = far - near
        if abs(direction[axis]) < 1e-10:
            return None
        offset = self.coordinates[axis].value()
        return near + direction * ((offset - near[axis]) / direction[axis])

    def pointer_moved(self, *args):
        if self.picking_constraint:
            return
        point = self.cursor_point() if self.points else None
        self.pointer.update([self.space_point(self.points[-1]), point] if point is not None else None)

    def scene_click(self):
        if self.picking_constraint:
            renderer = self.manager.plotter.renderer
            x, y = self.manager.plotter.iren.get_event_position()
            candidates = []
            for name, point in self.positions.items():
                renderer.SetWorldPoint(*point, 1.)
                renderer.WorldToDisplay()
                sx, sy, depth = renderer.GetDisplayPoint()
                distance = (x - sx) ** 2 + (y - sy) ** 2
                if 0 <= depth <= 1 and distance < 11 ** 2:
                    candidates.append((distance, depth, name))
            if candidates:
                _, _, name = min(candidates)
                if name in self.selected_points:
                    self.selected_points.remove(name)
                elif len(self.selected_points) < ARITY[self.relation.currentData()]:
                    self.selected_points.append(name)
                self.show_selected_points()
            return
        point = self.cursor_point(associative=True)
        if point is not None:
            self.append_point(point if isinstance(point, dict) else point.tolist())

    def update_preview(self):
        self.candidate = self.result_shape = None
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        params = {'groups': self.groups, 'constraints': self.constraints}
        feature = (Feature.create('3D Sketch', self.kind, params) if self.feature is None
                   else replace(self.feature, parameters=params))
        features = list(self.graph.features) if self.graph is not None else []
        if self.feature is None:
            features.append(feature)
        else:
            features = [feature if item.id == feature.id else item for item in features]
        try:
            candidate = FeatureGraph(features, self.graph.parameters if self.graph else {}, previous=self.graph)
            sketch = candidate.results[feature.id]
            from UI.model.profiles import indexed_sketch_edges
            samples = [[tuple(edge.position_at(t)) for _, edge in indexed_sketch_edges(tool, (0, 0, 1))
                        for t in np.linspace(0, 1, 21)] for tool in sketch.tools]
        except (ValueError, KeyError, RuntimeError) as exc:
            self.message.setText(str(exc))
            samples = [[self.space_point(point) for point in group['points']] for group in self.groups]
            self.positions = {name: point for group, points in zip(self.groups, samples)
                              for name, point in zip(group['point_ids'], points)}
            self.draw_curves(samples)
            self.show_constraints()
            return
        self.positions = sketch.point_positions
        self.draw_curves(samples)
        self.show_constraints(iter(sketch.reference_values))
        self.sketch_id = feature.id
        self.candidate, self.result_shape = candidate, sketch
        self.message.setText('Click the drawing plane or a visible solid vertex to add a point.')
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(True)

    def show_constraints(self, values=None):
        self.refresh_point_labels()
        row = self.constraint_list.currentRow()
        self.constraint_list.clear()
        for record in self.constraints:
            name = self.relation.itemText(self.relation.findData(record['kind']))
            if record.get('driven'):
                measured = next(values) if values is not None else None
                name += f' · ({measured:.3f})' if measured is not None else ' · Reference'
            elif record['kind'] in DIMENSIONS:
                name += f' · {record["value"]}'
            self.constraint_list.addItem(name)
        self.constraint_list.setCurrentRow(min(row, len(self.constraints) - 1))
        self.points_preview.update(list(self.positions.values()) or None, render=False)
        self.show_selected_points()
    def draw_curves(self, samples):
        while len(self.previews) < len(samples):
            self.previews.append(SketchPreview(self.manager.plotter, f'spatial_sketch_preview_{len(self.previews)}'))
        for index, preview in enumerate(self.previews):
            points = samples[index] if index < len(samples) else ()
            preview.update(points if len(points) > 1 else None, render=False)
        self.manager.plotter.render()
