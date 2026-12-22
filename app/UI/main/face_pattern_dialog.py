"""Transactional native face patterns and reviewable instance suppression."""
from dataclasses import replace

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.operation_fields import SelectionInput, compact_form
from UI.main.timeline_preview import TimelinePreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.expressions import evaluate_expression
from UI.model.body_pattern import CLOSED_BODY_PATH, MODEL_BODY_PATH, PLANAR_BODY_PATH
from UI.model.component_spatial_pattern import native_pattern_wire, spatial_path_reference
from UI.model.plane_along_path import NATIVE_PATH_TYPES
from UI.model.feature_graph import Feature
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.native_face_pattern import (FACE_PATTERN_KIND, FACE_PATH_START, FACE_PATH_SYMMETRIC, MAX_FACE_INSTANCES, FACE_MIXED_SEEDS, apply_face_pattern,
                                          face_pattern_seed_indices, face_pattern_slots, prepare_face_pattern,prepare_mixed_face_pattern)
from UI.model.path_pattern import eligible_sketch_paths, open_path
from UI.model.transforms import body_index_for_face


class FacePatternDialog(QtWidgets.QDialog):
    kind = FACE_PATTERN_KIND

    def __init__(self, manager, parent=None, *, editing=None, hidden_body_ids=(), translate=None):
        super().__init__(parent)
        self.setProperty('anchorUnderCube', True)
        self.manager, self.editing = manager, editing
        self.translate = translate if callable(translate) else lambda text: text
        tr = self.translate
        self.graph = manager.parametric_graph
        if self.graph is None:
            raise ValueError('Open a parametric solid before patterning faces.')
        self.prefix = self.graph.before(editing.id) if editing else self.graph
        self.source_id = self.prefix.latest_solid_id
        self.source = self.prefix.latest_solid
        if self.source is None:
            raise ValueError('Create a solid body before patterning faces.')
        self.features, self.results = self.prefix.features, self.prefix.results
        self.names = self.prefix.body_names.get(self.source_id, ())
        self.hidden = set(hidden_body_ids)
        self.values = self.graph.values_for(editing.id if editing is not None else None)
        self.feature = editing or Feature.create('Face Pattern', self.kind, {}, self.source_id)
        self.saved = saved = self.feature.parameters
        indices = manager.selected_face_ids or ({manager.selected_face_id} if manager.selected_face_id >= 0 else set())
        if editing:
            indices = face_pattern_seed_indices(self.source, self.source_id, self.names, saved.get('seed_faces'))
        self.indices = {i for i in indices if self.visible_face(i)}
        self.role = None if self.indices else 'faces'
        self.seed_key = self.seed = None
        self.preview_key = self.preview_geometry = None
        self.result_shape = self.candidate = None
        self.active_parameters = None
        self.markers = []
        self.slot_points = {}
        self.preview_actor = None
        self.history_widget = None
        self.closed = False
        self.suppression = {'rectangular': set(), 'circular': set(), 'path': set()}
        self.suppression.setdefault(saved.get('layout', 'rectangular'), set()).update(saved.get('suppressed_slots', ()))
        self.last_layout = saved.get('layout', 'rectangular')
        self.axis_edges = {}
        self.setWindowTitle(tr('Edit Face Pattern' if editing else 'Face Pattern'))
        self.setMinimumWidth(310)

        layout = QtWidgets.QVBoxLayout(self)
        self.form = form = compact_form()
        layout.addLayout(form)
        hint = QtWidgets.QLabel(tr('Select complete walls and the floor or top of a local recess or protrusion.'))
        hint.setWordWrap(True)
        form.addRow(hint)
        self.faces = SelectionInput(tr('pattern faces'), lambda: self.toggle_pick('faces'), self.clear_faces)
        form.addRow(tr('Faces to Pattern'), self.faces)
        self.mixed_regions=QtWidgets.QCheckBox(tr('Mixed recesses and protrusions'))
        self.mixed_regions.setObjectName('mixedFacePattern')
        self.mixed_regions.setToolTip(tr('Review disconnected complete cuts and joins on the same body, then copy them together.'))
        self.mixed_regions.setChecked(FACE_MIXED_SEEDS in saved)
        form.addRow(self.mixed_regions)
        self.pattern = QtWidgets.QComboBox()
        self.pattern.addItem(tr('Rectangular'), 'rectangular')
        self.pattern.addItem(tr('Circular'), 'circular')
        self.pattern.addItem(tr('Path'), 'path')
        self.pattern.setCurrentIndex(self.pattern.findData(self.last_layout))
        form.addRow(tr('Pattern'), self.pattern)

        self.axes, self.edge_pickers = {}, {}
        self.fields, self.sizes, self.distribution, self.symmetric = {}, {}, {}, {}
        self.count_sources, self.count_changed = {}, set()
        for tag, default, label in (('x', 'X', 'Direction 1'), ('y', 'Y', 'Direction 2'), ('c', 'Z', 'Rotation Axis')):
            combo = self.axes[tag] = QtWidgets.QComboBox()
            for world in 'XYZ':
                combo.addItem(world, world)
            combo.addItem(tr('Pick Straight Edge'), 'edge')
            for step in self.features:
                if isinstance(self.results.get(step.id), cad.Axis):
                    combo.addItem(step.name, {'kind': 'datum_axis', 'feature_id': step.id})
            choice = saved.get('axis_selection' if tag == 'c' else 'direction_' + tag, default)
            if isinstance(choice, dict) and choice.get('kind') == 'edge':
                self.axis_edges[tag] = choice
                choice = 'edge'
            index = combo.findData(choice)
            if index < 0:
                combo.addItem(tr('Unavailable construction axis'), choice)
                index = combo.count()-1
            combo.setCurrentIndex(index)
            form.addRow(tr(label), combo)
            picker = self.edge_pickers[tag] = SelectionInput(tr('pattern axis'),
                lambda _checked=False, tag=tag: self.toggle_pick(tag),
                lambda _checked=False, tag=tag: self.clear_axis(tag))
            form.addRow(picker)
            combo.currentIndexChanged.connect(lambda _index, tag=tag: self.change_axis(tag))
            qty = self.sizes[tag] = QtWidgets.QSpinBox()
            qty.setRange(2 if tag == 'c' else 1, MAX_FACE_INSTANCES)
            self.count_sources[tag] = saved.get('count' if tag == 'c' else 'count_' + tag, {'x': 2, 'y': 1, 'c': 4}[tag])
            qty.setValue(self.evaluated_count(self.count_sources[tag]))
            form.addRow(tr('Quantity' if tag == 'c' else f'Quantity {tag.upper()}'), qty)
            qty.valueChanged.connect(lambda _value, tag=tag: self.change_count(tag))
            symmetric = self.symmetric[tag] = QtWidgets.QCheckBox(tr('Symmetric' if tag == 'c' else f'Symmetric {tag.upper()}'))
            symmetric.setChecked(bool(saved.get('symmetric' if tag == 'c' else 'symmetric_' + tag, False)))
            form.addRow(symmetric)
            symmetric.toggled.connect(self.queue_refresh)
            if tag != 'c':
                distance = self.distribution[tag] = QtWidgets.QComboBox()
                distance.addItem(tr('Spacing'), 'spacing')
                distance.addItem(tr('Extent'), 'extent')
                kind = 'extent' if 'extent_' + tag in saved else 'spacing'
                distance.setCurrentIndex(distance.findData(kind))
                distance.setProperty('lastMode', kind)
                form.addRow(tr(f'Distance type {tag.upper()}'), distance)
                self.number(tag, f'Distance {tag.upper()}', saved.get(kind + '_' + tag, 10.))
                distance.currentIndexChanged.connect(lambda _index, tag=tag: self.change_distance(tag))

        self.number('angle', 'Angle', saved.get('angle', 360.), angular=True)
        for tag, center in zip('xyz', saved.get('center', (0., 0., 0.)), strict=True):
            self.number('center_' + tag, f'Center {tag.upper()}', center)
        self.path_list = QtWidgets.QComboBox()
        self.path_list.setObjectName('localFacePatternPath')
        self.path_list.addItem(tr('Choose a pattern path'), None)
        self.paths = tuple(eligible_sketch_paths(self.features, self.results, include_closed_circles=True))
        for label, path, wire in self.paths:
            self.path_list.addItem(label, {'circle_sketch': path} if wire.is_closed else path)
        self.path_list.addItem(tr('Model edges'), 'model')
        self.model_path_edges = set()
        self.saved_model_path = saved.get(MODEL_BODY_PATH)
        if self.saved_model_path:
            try:
                refs = next(iter(self.saved_model_path.values()))
                self.model_path_edges.update(resolve_reference(ref, self.source, self.source_id, body_names=self.names)
                                              for ref in refs[:-1])
            except (ValueError, StopIteration):
                self.model_path_edges.clear()
        source_choice = ('model' if self.saved_model_path else {'circle_sketch': saved['path']}
                         if saved.get(CLOSED_BODY_PATH) is True else saved.get('path'))
        self.path_list.setCurrentIndex(max(0, self.path_list.findData(source_choice)))
        form.addRow(tr('Pattern path'), self.path_list)
        self.path_edges = SelectionInput(tr('model path edges'), lambda: self.toggle_pick('model_path'),
                                         self.clear_model_path)
        form.addRow(self.path_edges)
        self.path_count = QtWidgets.QSpinBox()
        self.path_count.setRange(2, MAX_FACE_INSTANCES)
        self.count_sources['path'] = saved.get('count', 3)
        self.path_count.setValue(self.evaluated_count(self.count_sources['path']))
        self.path_count.valueChanged.connect(lambda _value: self.change_count('path'))
        form.addRow(tr('Total count'), self.path_count)
        self.path_distribution = QtWidgets.QComboBox()
        for label, key in (('Full path', 'full_path'), ('Spacing', 'spacing'), ('Extent', 'extent')):
            self.path_distribution.addItem(tr(label), key)
        self.path_distribution.setCurrentIndex(max(0, self.path_distribution.findData(saved.get('path_distribution',
                                                                                                  'full_path'))))
        form.addRow(tr('Distribution'), self.path_distribution)
        self.number('path_distance', 'Path distance', saved.get('path_distance', 10.))
        self.number('path_start', 'Start Point', saved.get(FACE_PATH_START, 0.), percent=True)
        self.symmetric_path = QtWidgets.QCheckBox(tr('Symmetric'))
        self.symmetric_path.setChecked(saved.get(FACE_PATH_SYMMETRIC, False))
        self.symmetric_path.toggled.connect(self.change_path_symmetry)
        form.addRow(self.symmetric_path)
        self.path_orientation = QtWidgets.QComboBox()
        self.path_orientation.addItem(tr('Identical'), False)
        self.path_orientation.addItem(tr('Path Direction'), True)
        self.path_orientation.setCurrentIndex(int(bool(saved.get('follow_path', False))))
        form.addRow(tr('Orientation'), self.path_orientation)
        self.reverse_path = QtWidgets.QCheckBox(tr('Reverse path'))
        self.reverse_path.setChecked(saved.get('reverse_path', False))
        form.addRow(self.reverse_path)
        self.canvas_slots = QtWidgets.QCheckBox(tr('Show instance markers'))
        self.canvas_slots.setToolTip(tr('Click a green or grey instance marker to include or suppress it.'))
        form.addRow(self.canvas_slots)

        self.slot_list = QtWidgets.QListWidget()
        self.slot_list.setAccessibleName(tr('Pattern instances'))
        self.slot_list.setMaximumHeight(115)
        self.slot_list.itemChanged.connect(self.change_slot)
        form.addRow(tr('Pattern instances'), self.slot_list)
        self.result_preview = QtWidgets.QCheckBox(tr('Preview'))
        self.result_preview.setChecked(True)
        form.addRow(self.result_preview)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setAccessibleName(tr('Face Pattern status'))
        form.addRow(self.message)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(110)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self.pattern.currentIndexChanged.connect(self.change_pattern)
        self.mixed_regions.toggled.connect(self.queue_refresh)
        self.result_preview.toggled.connect(self.queue_refresh)
        self.canvas_slots.toggled.connect(self.change_canvas_slots)
        for signal in (self.path_list.currentIndexChanged, self.path_distribution.currentIndexChanged,
                       self.path_orientation.currentIndexChanged,
                       self.reverse_path.toggled):
            signal.connect(self.queue_refresh)

        self.input_actor = manager.plotter.actors.get('main_part')
        if editing:
            self.history_widget = TimelinePreview(manager)
            self.history_widget.show_solid(self.source_id, pickable=True)
            self.input_actor = self.history_widget.actor
        self.input_opacity = self.input_actor.GetProperty().GetOpacity() if self.input_actor else 1.
        self.finished.connect(self.cleanup)
        try:
            self.refresh()
        except BaseException:
            self.cleanup()
            raise

    def number(self, key, label, value, *, angular=False, percent=False):
        field = self.fields[key] = ExpressionSpinBox()
        field.setDecimals(6)
        field.setRange(-360. if angular else -1.e6, 360. if angular else 1.e6)
        if angular:
            field.setSuffix('°')
        elif percent:
            field.setRange(0., 100.)
            field.setSuffix(' %')
        else:
            field.set_length_unit(self.manager.document_units)
        field.load_parameter(value, self.values)
        field.valueChanged.connect(self.queue_refresh)
        self.form.addRow(self.translate(label), field)

    def evaluated_number(self, arg):
        return evaluate_expression(str(arg), self.values)

    def evaluated_count(self, arg):
        number = self.evaluated_number(arg)
        if not number.is_integer() or not 1 <= number <= MAX_FACE_INSTANCES:
            raise ValueError(f'Choose a whole number from 1 to {MAX_FACE_INSTANCES}.')
        return int(number)

    def change_count(self, tag):
        self.count_changed.add(tag)
        self.queue_refresh()

    def count_value(self, tag):
        if tag in self.count_changed:
            field = self.path_count if tag == 'path' else self.sizes[tag]
            return field.value()
        return self.count_sources[tag]

    def value(self, field):
        stored = field.stored_expression()
        return field.value() if stored is None else stored

    def change_distance(self, tag):
        combo, field = self.distribution[tag], self.fields[tag]
        old, new = combo.property('lastMode'), combo.currentData()
        if old != new:
            n = max(1, self.sizes[tag].value()-1)
            raw = self.value(field)
            operator = '*' if new == 'extent' else '/'
            target = f'({raw}) {operator} {n}' if isinstance(raw, str) else raw*n if new == 'extent' else raw/n
            with QtCore.QSignalBlocker(field):
                field.load_parameter(target, self.values)
            combo.setProperty('lastMode', new)
        self.queue_refresh()

    def visible_face(self, index):
        owner = body_index_for_face(self.source, index)
        return owner is not None and owner < len(self.names) and self.names[owner] not in self.hidden

    def change_pattern(self):
        if self.role in ('x', 'y', 'c', 'model_path'):
            self.role = None
        self.queue_refresh()

    def change_axis(self, tag):
        if self.axes[tag].currentData() == 'edge' and tag not in self.axis_edges:
            self.role = tag
        elif self.role == tag:
            self.role = None
        self.queue_refresh()

    def toggle_pick(self, role):
        self.role = None if self.role == role else role
        self.queue_refresh()

    def clear_faces(self):
        self.indices.clear()
        self.role = 'faces'
        self.queue_refresh()

    def clear_axis(self, tag):
        self.axis_edges.pop(tag, None)
        self.role = tag
        self.queue_refresh()

    @staticmethod
    def _allows_model_path_edge(edge):
        return edge.geom_type in NATIVE_PATH_TYPES and (not edge.is_closed or edge.geom_type == cad.GeomType.CIRCLE)

    def clear_model_path(self):
        self.model_path_edges.clear()
        self.saved_model_path = None
        self.role = 'model_path'
        self.queue_refresh()

    def _path_closed(self):
        choice = self.path_list.currentData()
        if choice != 'model':
            return isinstance(choice, dict)
        if self.saved_model_path:
            return 'circle' in self.saved_model_path
        return len(self.model_path_edges) == 1 and self.source.edges()[next(iter(self.model_path_edges))].is_closed

    def change_path_symmetry(self, enabled):
        if enabled and self.fields['path_start'].value() == 0.:
            self.fields['path_start'].setValue(50.)
        self.queue_refresh()

    def cancel_geometry_pick(self):
        if self.role is None:
            return False
        self.role = None
        self.queue_refresh()
        return True

    def change_canvas_slots(self, enabled):
        if enabled:
            self.role = None
        self.queue_refresh()

    def canvas_slot_at_cursor(self):
        renderer = self.manager.plotter.renderer
        x, y = self.manager.plotter.iren.get_event_position()
        hits = []
        for slot, point in self.slot_points.items():
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            sx, sy, depth = renderer.GetDisplayPoint()
            distance = (x - sx)**2 + (y - sy)**2
            if 0. <= depth <= 1. and distance <= 14.**2:
                hits.append((distance, slot))
        hits.sort()
        if len(hits) > 1 and abs(hits[1][0]-hits[0][0]) < 4.:
            self.message.setText(self.translate('Instance markers overlap here. Use the instance list instead.'))
            return None
        return hits[0][1] if hits else None

    def scene_click(self):
        role = self.role
        if role is None and self.canvas_slots.isChecked() and (slot := self.canvas_slot_at_cursor()) is not None:
            self.suppression[self.pattern.currentData()].symmetric_difference_update({slot})
            self.queue_refresh()
            return
        if role is None and self.manager.control_modifier_active():
            role = 'faces'
        if role is None or self.input_actor is None:
            return
        face, _ = self.manager._get_face_under_mouse(self.input_actor)
        if not self.visible_face(face):
            return
        if role == 'faces':
            self.indices.symmetric_difference_update({face})
        else:
            local = tuple(self.source.faces()[face].edges())
            edges = list(self.source.edges())
            candidates = [i for i, edge in enumerate(edges) if any(edge.is_same(item) for item in local)
                          and (self._allows_model_path_edge(edge) if role == 'model_path'
                               else edge.geom_type == cad.GeomType.LINE)]
            index = self.manager._nearest_edge(edges, candidates)
            if index is None:
                message = ('Click closer to a supported model path edge.' if role == 'model_path'
                           else 'Click closer to a straight edge.')
                self.message.setText(self.translate(message))
                return
            if role == 'model_path':
                self.model_path_edges.symmetric_difference_update({index})
                self.saved_model_path = None
                self.queue_refresh()
                return
            try:
                reference = make_reference(self.source_id, self.source, 'edge', index, self.names, body_frame=True)
            except ValueError as exc:
                self.message.setText(self.translate(str(exc)))
                return
            self.axis_edges[role] = {'kind': 'edge', 'reference': reference}
            self.role = None
        self.queue_refresh()

    def change_slot(self, item):
        slot = item.data(QtCore.Qt.UserRole)
        disabled = self.suppression[self.pattern.currentData()]
        if item.checkState() == QtCore.Qt.Checked:
            disabled.discard(slot)
        else:
            disabled.add(slot)
        self.queue_refresh()

    def _axis(self, tag):
        value = self.axes[tag].currentData()
        if value == 'edge':
            value = self.axis_edges.get(tag)
            if value is None:
                raise ValueError('Select a straight edge or construction axis.')
        return value

    def _layout(self, layout):
        params = {'layout': layout}
        if layout == 'path':
            choice = self.path_list.currentData()
            if choice is None:
                raise ValueError('Choose a sketch path or select model edges for the face pattern.')
            params.update(count=self.count_value('path'), follow_path=self.path_orientation.currentData(),
                          reverse_path=self.reverse_path.isChecked(), path_distribution=self.path_distribution.currentData(),
                          path_distance=self.value(self.fields['path_distance']))
            if choice == 'model':
                params[MODEL_BODY_PATH] = (self.saved_model_path or spatial_path_reference(
                    self.source, self.source_id, self.names, sorted(self.model_path_edges)))
            elif isinstance(choice, dict):
                params['path'] = choice['circle_sketch']
                params[CLOSED_BODY_PATH] = True
            else:
                params['path'] = choice
                wire = next((wire for _, refs, wire in self.paths if refs == choice), None)
                if params['follow_path'] and wire is not None and (len(wire.edges()) != 1
                        or wire.edges()[0].geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE)):
                    params[PLANAR_BODY_PATH] = True
            if (start := self.value(self.fields['path_start'])) != 0.:
                params[FACE_PATH_START] = start
            if self.symmetric_path.isChecked() and not self._path_closed():
                params[FACE_PATH_SYMMETRIC] = True
        elif layout == 'circular':
            params.update(count=self.count_value('c'), angle=self.value(self.fields['angle']),
                          axis_selection=self._axis('c'), symmetric=self.symmetric['c'].isChecked())
            if isinstance(params['axis_selection'], str):
                params['center'] = [self.value(self.fields['center_' + axis]) for axis in 'xyz']
        else:
            for tag in 'xy':
                distance = self.distribution[tag].currentData()
                n = self.sizes[tag].value()
                params.update({'count_' + tag: self.count_value(tag), 'direction_' + tag: self._axis(tag) if n > 1 else tag.upper(),
                               distance + '_' + tag: self.value(self.fields[tag]),
                               'symmetric_' + tag: self.symmetric[tag].isChecked()})
        return params

    def _show_slots(self, slots, disabled):
        with QtCore.QSignalBlocker(self.slot_list):
            self.slot_list.clear()
            for slot, _ in slots:
                label = slot
                if ',' in slot:
                    x, y = slot.split(',', 1)
                    label = f'X {x} · Y {y}'
                item = QtWidgets.QListWidgetItem(label)
                item.setData(QtCore.Qt.UserRole, slot)
                item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
                item.setCheckState(QtCore.Qt.Unchecked if slot in disabled else QtCore.Qt.Checked)
                self.slot_list.addItem(item)

    def _show_fields(self, layout):
        circular, path_layout = layout == 'circular', layout == 'path'
        for tag, combo in self.axes.items():
            present = not path_layout and (tag == 'c') == circular
            active = present and (tag == 'c' or self.sizes[tag].value() > 1)
            self.form.setRowVisible(combo, active)
            self.form.setRowVisible(self.sizes[tag], present)
            self.form.setRowVisible(self.symmetric[tag], active)
            picker = self.edge_pickers[tag]
            picker.set_selection(self.translate('Edge selected' if tag in self.axis_edges else 'Select'),
                                 tag in self.axis_edges, picking=self.role == tag)
            self.form.setRowVisible(picker, active and combo.currentData() == 'edge')
            if not active and self.role == tag:
                self.role = None
        for tag in 'xy':
            active = layout == 'rectangular' and self.sizes[tag].value() > 1
            self.form.setRowVisible(self.fields[tag], active)
            self.form.setRowVisible(self.distribution[tag], active)
        self.form.setRowVisible(self.fields['angle'], circular)
        for tag in 'xyz':
            self.form.setRowVisible(self.fields['center_' + tag], circular and self.axes['c'].currentData() in tuple('XYZ'))
        for widget in (self.path_list, self.path_count, self.path_distribution, self.path_orientation, self.reverse_path,
                       self.fields['path_start'], self.symmetric_path):
            self.form.setRowVisible(widget, path_layout)
        model = path_layout and self.path_list.currentData() == 'model'
        if not model and self.role == 'model_path':
            self.role = None
        self.form.setRowVisible(self.path_edges, model)
        self.path_edges.set_selection(self.translate('{count} model edges selected').format(count=len(self.model_path_edges)),
                                      bool(self.saved_model_path or self.model_path_edges),
                                      picking=self.role == 'model_path')
        self.symmetric_path.setEnabled(not self._path_closed())
        self.form.setRowVisible(self.fields['path_distance'],
                                path_layout and self.path_distribution.currentData() != 'full_path')

    def _mark_instance_slots(self, slots, disabled):
        if not self.canvas_slots.isChecked():
            return
        # The opening is a visible feature anchor for both a pocket and a
        # boss. Multiple seed regions share one suppression address.
        cap = max((face for caps in self.seed.supports for face in caps), key=lambda face: face.area)
        for slot, pose in slots:
            self.slot_points[slot] = tuple(cap.moved(pose).center())
        for suppressed, color in ((False, '#81e9a1'), (True, '#9ca7ab')):
            points = [point for slot, point in self.slot_points.items() if (slot in disabled) == suppressed]
            if points:
                self.markers.append(self.manager._highlight_geometry(pv.PolyData(np.asarray(points)), color, size=13))

    def _mark_path(self, params):
        if params['layout'] != 'path':
            return
        wire = (native_pattern_wire(params[MODEL_BODY_PATH], params['reverse_path'], self.results,
                                    {self.source_id: self.names})[0] if MODEL_BODY_PATH in params
                else open_path(params['path'], self.results, params['reverse_path'],
                               closed_circle=params.get(CLOSED_BODY_PATH, False)))
        points = np.asarray([tuple(wire.position_at(t)) for t in np.linspace(0., 1., 97)])
        self.markers.append(self.manager._highlight_geometry(pv.lines_from_points(points), '#e6ab54', width=3))

    def _clear_overlay(self):
        for actor in self.markers:
            self.manager.highlight_renderer.RemoveActor(actor)
        self.markers.clear()
        self.slot_points.clear()
        if self.preview_actor is not None:
            self.manager.plotter.remove_actor(self.preview_actor, render=False)
            self.preview_actor = None
        if self.input_actor is not None:
            self.input_actor.GetProperty().SetOpacity(self.input_opacity)

    def queue_refresh(self, *_):
        self.ok.setEnabled(False)
        self.timer.start()

    def refresh(self):
        if self.closed:
            return
        self.timer.stop()
        self._clear_overlay()
        self.result_shape = self.active_parameters = None
        self.ok.setEnabled(False)
        layout = self.pattern.currentData()
        self._show_fields(layout)
        if self.role == 'model_path':
            for index in sorted(self.model_path_edges):
                edge = self.source.edges()[index]
                self.markers.append(self.manager._highlight_geometry(self.manager.sketch_edge_mesh(edge), '#e6ab54', width=4))
        faces_caption = (self.translate('{count} faces selected').format(count=len(self.indices)) if self.indices
                         else self.translate('Select'))
        self.faces.set_selection(faces_caption, bool(self.indices), picking=self.role == 'faces')
        if self.indices and self.input_actor is not None:
            mesh = self.manager._face_mesh(self.indices, self.input_actor)
            self.markers.append(self.manager._highlight_geometry(mesh, '#61b5ef', opacity=.45))
        self._show_slots((), set())
        try:
            params = self._layout(layout)
            slots = face_pattern_slots(params, self.source, self.source_id, self.names, self.results,
                                       self.evaluated_number, self.evaluated_count, include_suppressed=True)
            disabled = self.suppression[layout]
            disabled.intersection_update(slot for slot, _ in slots)
            self._show_slots(slots, disabled)
            self._mark_path(params)
            copies = [(slot, pose) for slot, pose in slots if slot not in disabled]
            if not self.indices:
                raise ValueError('Select the faces to pattern in the scene.')
            key = tuple(sorted(self.indices))
            seed_key=(key,self.mixed_regions.isChecked())
            if seed_key != self.seed_key:
                self.seed=(prepare_mixed_face_pattern(self.source,key) if self.mixed_regions.isChecked()
                           else prepare_face_pattern(self.source,key))
                self.seed_key=seed_key
            self._mark_instance_slots(slots, disabled)
            if not copies:
                raise ValueError('Keep at least one pattern instance besides the original.')
            references = [make_reference(self.source_id, self.source, 'face', index, self.names, body_frame=True)
                          for index in key]
            if not all(ref.get('body_frame') is True for ref in references):
                raise ValueError('Face pattern needs exact saved faces on a named body.')
            params.update(seed_faces=references, seed_operation=self.seed.operation, seed_regions=len(self.seed.material),
                          suppressed_slots=sorted(disabled))
            if self.mixed_regions.isChecked():
                params[FACE_MIXED_SEEDS]=self.seed.record(key)
            if params != self.preview_key:
                self.preview_geometry = apply_face_pattern(self.source, self.seed, copies)
                self.preview_key = params
            result = self.preview_geometry
            if self.result_preview.isChecked():
                mesh = b123d_to_pro_mesh(result.solids()[self.seed.owner], .025, .16)
                if self.input_actor is not None:
                    self.input_actor.GetProperty().SetOpacity(min(.28, self.input_opacity))
                self.preview_actor = self.manager.plotter.add_mesh(mesh, name='native_face_pattern_preview',
                    color='#54b6ca', opacity=.67, pickable=False, reset_camera=False, render=False)
            self.active_parameters, self.result_shape = params, result
            count = len(copies)
            label = 'Mixed Cut and Join' if self.seed.operation=='mixed' else 'Cut' if self.seed.operation=='cut' else 'Join'
            self.message.setText(self.translate('{operation}: {count} enabled instances').format(
                operation=self.translate(label), count=count))
            self.ok.setEnabled(self.role not in ('x', 'y', 'c', 'model_path'))
        except (ValueError, KeyError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()

    def accept(self):
        if self.timer.isActive():
            self.refresh()
        if not self.ok.isEnabled() or self.active_parameters is None:
            return
        try:
            if self.manager.parametric_graph is not self.graph:
                raise ValueError('The model changed. Reopen Face Pattern.')
            feature = replace(self.feature, parameters=self.active_parameters, input_id=self.source_id)
            if self.editing:
                self.candidate = self.graph if feature == self.editing else self.graph.replacing(feature)
            else:
                self.candidate = self.graph.inserting(len(self.graph.features), [feature])
            if feature.id not in self.candidate.results:
                raise ValueError(self.candidate.blocked.get(feature.id, 'Face Pattern failed to rebuild.'))
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return
        super().accept()

    def cleanup(self, *_):
        self.closed = True
        self.timer.stop()
        self._clear_overlay()
        if self.history_widget is not None:
            self.history_widget.close()
            self.history_widget = None
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()
