"""Review and pattern several additive or subtractive operations in native Timeline order."""
from dataclasses import replace

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.operation_fields import SelectionInput, compact_form
from UI.main.timeline_preview import TimelinePreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.body_pattern import BODY_PATTERN_OPTIONS
from UI.model.body_visibility import resolve_solid_body_reference
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature
from UI.model.feature_pattern import PATTERNABLE_FEATURES
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.body_pattern import CLOSED_BODY_PATH, MODEL_BODY_PATH, PLANAR_BODY_PATH
from UI.model.component_spatial_pattern import native_pattern_wire, spatial_path_reference
from UI.model.plane_along_path import NATIVE_PATH_TYPES
from UI.model.ordered_feature_pattern import (ADJUST_STRATEGY, MAX_COPIES, NATIVE_ENDS, ORDERED_FIELD, PLANAR_LIMITS, apply_reviewed_pattern,
                                               ordered_slots, review_sequence, seed_base_id)
from UI.model.path_pattern import eligible_sketch_paths, open_path
from UI.model.transforms import body_index_for_face


class OrderedFeaturePatternDialog(QtWidgets.QDialog):
    kind = 'feature_pattern'

    def __init__(self, manager, parent=None, *, editing=None, selection=(), hidden_body_ids=(), translate=None,
                 open_single=None):
        super().__init__(parent)
        self.setProperty('anchorUnderCube', True)
        self.manager, self.editing = manager, editing
        self.graph = manager.parametric_graph
        self.translate = tr = translate if callable(translate) else lambda text: text
        self.prefix = self.graph.before(editing.id) if editing else self.graph
        self.source_id = self.prefix.latest_solid_id
        self.source = self.prefix.latest_solid
        if self.source is None:
            raise ValueError('Create a parametric solid operation before starting a feature pattern.')
        self.names = self.prefix.body_names[self.source_id]
        self.features, self.results = self.prefix.features, self.prefix.results
        self.bodies = list(self.source.solids())
        self.edges, self.faces = tuple(self.source.edges()), tuple(self.source.faces())
        self.hidden = set(hidden_body_ids)
        self.values = self.graph.values_for(editing.id if editing else None)
        self.feature = editing or Feature.create('Feature Pattern', self.kind, {}, self.source_id)
        stored = self.feature.parameters.get(ORDERED_FIELD, {})
        settings = stored.get('placement', {})
        self.current_layout = settings.get('layout', 'rectangular')
        if self.current_layout == 'path_direction':
            self.current_layout = 'path'
        self.suppression = {key: set() for key in ('rectangular', 'circular', 'path')}
        self.suppression[self.current_layout].update(settings.get(BODY_PATTERN_OPTIONS, {}).get('suppressed_slots', ()))
        self.options = settings.get(BODY_PATTERN_OPTIONS, {})
        self.reference_edges = {}
        self.pick_axis = None
        self.preview_key = self.preview_geometry = self.preview_mesh = self.preview_actor = None
        self.review_key = self.reviewed = None
        self.result_shape = self.candidate = self.active_feature = None
        self.history_widget = None
        self.slot_points, self.overlays = {}, []
        self.axis_controls, self.axis_pickers, self.fields, self.sizes, self.length_modes = {}, {}, {}, {}, {}
        self.closed = False
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(110)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self.setWindowTitle(tr('Edit Feature Pattern' if editing else 'Feature Pattern'))
        self.setMinimumWidth(310)

        main = QtWidgets.QVBoxLayout(self)
        self.form = compact_form()
        main.addLayout(self.form)
        self.operations = QtWidgets.QListWidget()
        self.operations.setAccessibleName(tr('Operations to Pattern'))
        self.operations.setMaximumHeight(120)
        self._populate_operations(stored, selection)
        self.form.addRow(tr('Operations to Pattern'), self.operations)
        self.operations.itemChanged.connect(self.queue_refresh)
        self.scope = QtWidgets.QLabel()
        self.scope.setWordWrap(True)
        self.form.addRow(tr('Target body'), self.scope)
        self.calculation = self.combo('Compute Type', [('Optimized', 'optimized'), ('Identical', 'identical'), ('Adjust', 'adjust')],
                                      stored.get('mode', 'identical'))
        self.explanation = QtWidgets.QLabel()
        self.explanation.setWordWrap(True)
        self.form.addRow(self.explanation)
        self.layout_choice = self.combo('Pattern', [('Rectangular', 'rectangular'), ('Circular', 'circular'),
            ('Path', 'path')], self.current_layout, onchange=self.switch_layout)

        for key in 'xy':
            self.make_axis(key, f'Direction {key.upper()}', settings.get('direction_' + key, key.upper()))
            self.make_count(key, f'Total count {key.upper()}', settings.get('count_' + key, 2 if key == 'x' else 1))
            mode = 'extent' if 'extent_' + key in settings else 'spacing'
            self.length_modes[key] = self.combo(f'Distribution {key.upper()}',
                [('Spacing', 'spacing'), ('Extent', 'extent')], mode,
                onchange=lambda _idx=0, key=key: self.convert_distance(key))
            self.length_modes[key].setProperty('lastMode', mode)
            self.number(key, f'Distance {key.upper()}', settings.get(mode + '_' + key, 20.))
            self.checkbox('sym_' + key, 'Symmetric ' + key.upper(), settings.get('symmetric_' + key, False))

        self.make_axis('c', 'Rotation Axis', settings.get('axis_selection', settings.get('axis', 'Z')))
        self.make_count('c', 'Total count', settings.get('count', 4) if self.current_layout == 'circular' else 4, minimum=2)
        self.circular_mode = self.combo('Distribution', [('Full', 'full'), ('Partial', 'partial'),
            ('Symmetric', 'symmetric')], self.options.get('circular_distribution', 'full'))
        self.number('angle', 'Total angle (°)', settings.get('angle', 180.), unit='angle')
        self.checkbox('reverse_circle', 'Reverse direction', self.read_numeric(settings.get('angle', 180.)) < 0.)
        for key, value in zip('xyz', settings.get('center', (0., 0., 0.)), strict=True):
            self.number('center_' + key, 'Center ' + key.upper(), value)

        self.paths = tuple(eligible_sketch_paths(self.features, self.results, include_closed_circles=True))
        self.model_path_edges = set()
        self.saved_model_path = settings.get(MODEL_BODY_PATH)
        if self.saved_model_path:
            try:
                refs = next(iter(self.saved_model_path.values()))
                self.model_path_edges.update(resolve_reference(ref, self.source, self.source_id, body_names=self.names)
                                              for ref in refs[:-1])
            except (ValueError, StopIteration):
                self.model_path_edges.clear()
        source_choice = ('model' if self.saved_model_path else {'circle_sketch': settings['path']}
                         if settings.get(CLOSED_BODY_PATH) is True else settings.get('path'))
        self.path = self.combo('Pattern path', [('Choose a pattern path', None),
            *((label, {'circle_sketch': refs} if wire.is_closed else refs) for label, refs, wire in self.paths),
            ('Model edges', 'model')], source_choice)
        self.path.setObjectName('orderedFeaturePatternPath')
        self.path_edges = SelectionInput(tr('model path edges'), lambda: self.toggle_axis('path'), self.clear_model_path)
        self.form.addRow(self.path_edges)
        self.make_count('p', 'Total count', settings.get('count', 3) if self.current_layout == 'path' else 3, minimum=2)
        self.path_mode = self.combo('Distribution', [('Full path', 'full_path'), ('Spacing', 'spacing'),
            ('Extent', 'extent')], settings.get('path_distribution', 'full_path'))
        self.orientation = self.combo('Orientation', [('Identical', 'path'), ('Path Direction', 'path_direction')],
                                      settings.get('layout', 'path'))
        path_distance = settings.get('distance', 10.)
        self.number('path_distance', 'Distance', path_distance if self.read_numeric(path_distance) > 0. else 10.)
        self.number('start', 'Start Point', self.options.get('path_start_percent', 0.), unit='percent')
        self.checkbox('reverse_path', 'Reverse path', settings.get('reverse', False))
        self.checkbox('symmetric_path', 'Symmetric', self.options.get('symmetric_path', False))

        self.canvas_slots = self.checkbox('markers', 'Show instance markers', False)
        self.canvas_slots.setToolTip(tr('Click a green or grey instance marker to include or suppress it.'))
        self.slots = QtWidgets.QListWidget()
        self.slots.setAccessibleName(tr('Pattern instances'))
        self.slots.setMaximumHeight(100)
        self.slots.itemChanged.connect(self.change_slot)
        self.form.addRow(tr('Pattern instances'), self.slots)
        self.preview = self.checkbox('preview', 'Preview', True)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setAccessibleName(tr('Feature Pattern status'))
        self.form.addRow(self.message)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.buttons = buttons
        main.addWidget(buttons)
        if open_single is not None and not editing:
            alternative = QtWidgets.QPushButton(tr('Use single-operation pattern'))
            alternative.clicked.connect(lambda: self._switch_to_single(open_single))
            main.addWidget(alternative)

        self.input_actor = manager.plotter.actors.get('main_part')
        self.input_opacity = self.input_actor.GetProperty().GetOpacity() if self.input_actor else 1.
        self.finished.connect(self.cleanup)
        try:
            if editing:
                self.history_widget = TimelinePreview(manager)
                self.history_widget.show_solid(self.source_id, pickable=True)
                self.input_actor = self.history_widget.actor
                self.input_opacity = self.input_actor.GetProperty().GetOpacity() if self.input_actor else 1.
            self.refresh()
        except BaseException:
            self.cleanup()
            raise

    def _switch_to_single(self, callback):
        self.reject()
        QtCore.QTimer.singleShot(0, callback)

    def _populate_operations(self, stored, selection):
        reviewed = {row['step_id'] for row in stored.get('steps', ())}
        selected = reviewed if self.editing else set(selection)
        eligible = []
        for position, step in enumerate(self.features, 1):
            baseline = seed_base_id(step)
            if (step.kind not in PATTERNABLE_FEATURES or step.id not in self.results
                    or baseline is None or baseline not in self.results
                    or step.parameters.get('operation') == 'new_body'):
                continue
            before, after = (self.prefix.body_names.get(key, ()) for key in (baseline, step.id))
            if before and len(before) == len(after) and set(before) == set(after):
                eligible.append((position, step))
        if not self.editing and eligible and not selected.intersection(step.id for _, step in eligible):
            selected = {eligible[-1][1].id}
        for position, step in eligible:
            item = QtWidgets.QListWidgetItem(f'{position}. {step.name}')
            item.setData(QtCore.Qt.UserRole, step.id)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Checked if step.id in selected else QtCore.Qt.Unchecked)
            self.operations.addItem(item)

    def selected_steps(self):
        return [self.operations.item(i).data(QtCore.Qt.UserRole) for i in range(self.operations.count())
                if self.operations.item(i).checkState() == QtCore.Qt.Checked]

    def combo(self, label, options, value, *, onchange=None):
        combo = QtWidgets.QComboBox()
        for title, key in options:
            combo.addItem(self.translate(title), key)
        combo.setCurrentIndex(max(0, combo.findData(value)))
        combo.currentIndexChanged.connect(onchange or self.queue_refresh)
        self.form.addRow(self.translate(label), combo)
        return combo

    def make_axis(self, key, label, value):
        if isinstance(value, dict) and value.get('kind') in ('edge', 'circular_edge'):
            self.reference_edges[key] = value
            value = 'edge'
        options = [(name, name) for name in 'XYZ']
        options.append(('Straight or circular edge' if key == 'c' else 'Straight edge', 'edge'))
        options.extend((step.name, {'kind': 'datum_axis', 'feature_id': step.id}) for step in self.features
                       if isinstance(self.results.get(step.id), cad.Axis))
        if not any(item == value for _, item in options):
            options.append(('Unavailable construction axis', value))
        self.axis_controls[key] = self.combo(label, options, value,
                                             onchange=lambda _idx=0: self.change_axis(key))
        picker = self.axis_pickers[key] = SelectionInput(self.translate('pattern axis'), lambda: self.toggle_axis(key),
                                                        lambda: self.clear_axis(key))
        self.form.addRow(picker)

    def checkbox(self, key, label, state):
        result = self.fields[key] = QtWidgets.QCheckBox(self.translate(label))
        result.setChecked(state)
        result.toggled.connect(self.queue_refresh)
        self.form.addRow(result)
        return result

    def make_count(self, key, label, seed, minimum=1):
        field = QtWidgets.QSpinBox()
        field.setRange(minimum, MAX_COPIES + 1)
        value = self.read_count(seed)
        field.setValue(value)
        field.valueChanged.connect(self.queue_refresh)
        self.sizes[key] = (field, seed, value)
        self.form.addRow(self.translate(label), field)

    def number(self, key, label, value, *, unit='length'):
        field = self.fields[key] = ExpressionSpinBox()
        lo, hi = {'length': (-1.e8, 1.e8), 'angle': (-360., 360.), 'percent': (0., 100.)}[unit]
        field.setDecimals(8)
        field.setRange(lo, hi)
        if unit == 'length':
            field.set_length_unit(self.manager.document_units)
        else:
            field.setSuffix('°' if unit == 'angle' else '%')
        field.load_parameter(value, self.values)
        field.valueChanged.connect(self.queue_refresh)
        field.editingFinished.connect(self.queue_refresh)
        self.form.addRow(self.translate(label), field)

    def read_numeric(self, value):
        return evaluate_expression(str(value), self.values)

    def read_count(self, value):
        number = self.read_numeric(value)
        if not number.is_integer() or not 1 <= number <= MAX_COPIES + 1:
            raise ValueError(f'Use whole quantities from 1 to {MAX_COPIES + 1}.')
        return int(number)

    def count_input(self, key):
        field, authored, original = self.sizes[key]
        return authored if field.value() == original else field.value()

    def number_input(self, key):
        return self.fields[key].stored_expression() or self.fields[key].value()

    def convert_distance(self, key):
        combo = self.length_modes[key]
        old, mode = combo.property('lastMode'), combo.currentData()
        if old != mode:
            combo.setProperty('lastMode', mode)
            count = max(1, self.sizes[key][0].value() - 1)
            raw = self.number_input(key)
            target = (f'({raw}) {"*" if mode == "extent" else "/"} {count}' if isinstance(raw, str)
                      else raw * count if mode == 'extent' else raw / count)
            with QtCore.QSignalBlocker(self.fields[key]):
                self.fields[key].load_parameter(target, self.values)
        self.queue_refresh()

    def switch_layout(self, *_):
        self.current_layout = self.layout_choice.currentData()
        self.pick_axis = None
        self.queue_refresh()

    def change_axis(self, key):
        if self.axis_controls[key].currentData() == 'edge' and key not in self.reference_edges:
            self.pick_axis = key
        elif self.pick_axis == key:
            self.pick_axis = None
        self.queue_refresh()

    def toggle_axis(self, key):
        self.pick_axis = None if self.pick_axis == key else key
        self.queue_refresh()

    def clear_axis(self, key):
        self.reference_edges.pop(key, None)
        self.pick_axis = key
        self.queue_refresh()

    @staticmethod
    def _allows_model_path_edge(edge):
        return edge.geom_type in NATIVE_PATH_TYPES and (not edge.is_closed or edge.geom_type == cad.GeomType.CIRCLE)

    def clear_model_path(self):
        self.model_path_edges.clear()
        self.saved_model_path = None
        self.pick_axis = 'path'
        self.queue_refresh()

    def _path_closed(self):
        selection = self.path.currentData()
        if selection != 'model':
            return isinstance(selection, dict)
        if self.saved_model_path:
            return 'circle' in self.saved_model_path
        return len(self.model_path_edges) == 1 and self.edges[next(iter(self.model_path_edges))].is_closed

    def cancel_geometry_pick(self):
        if self.pick_axis is None:
            return False
        self.pick_axis = None
        self.queue_refresh()
        return True

    def axis(self, key):
        value = self.axis_controls[key].currentData()
        if value == 'edge':
            value = self.reference_edges.get(key)
            if value is None:
                raise ValueError('Select a straight edge or construction axis.')
        return value

    def placement(self):
        mode = self.current_layout
        options = {}
        args = {'layout': mode, BODY_PATTERN_OPTIONS: options}
        if mode == 'rectangular':
            for key in 'xy':
                distribution = self.length_modes[key].currentData()
                args.update({'count_' + key: self.count_input(key), 'direction_' + key: (
                    self.axis(key) if self.sizes[key][0].value() > 1 else key.upper()),
                    distribution + '_' + key: self.number_input(key)})
                if self.fields['sym_' + key].isChecked():
                    args['symmetric_' + key] = True
        elif mode == 'circular':
            selection = self.axis('c')
            if isinstance(selection, str):
                args.update(axis=selection, center=[self.number_input('center_' + key) for key in 'xyz'])
            else:
                args['axis_selection'] = selection
            circular = self.circular_mode.currentData()
            args.update(count=self.count_input('c'), angle=(-360. if self.fields['reverse_circle'].isChecked() else 360.)
                        if circular == 'full' else self.number_input('angle'))
            options['circular_distribution'] = circular
        else:
            path = self.path.currentData()
            if path is None:
                raise ValueError('Choose a sketch path or select model edges for the feature pattern.')
            distribution = self.path_mode.currentData()
            args.update(layout=self.orientation.currentData(), count=self.count_input('p'),
                        reverse=self.fields['reverse_path'].isChecked(), path_distribution=distribution,
                        distance=0. if distribution == 'full_path' else self.number_input('path_distance'))
            if path == 'model':
                args[MODEL_BODY_PATH] = (self.saved_model_path or spatial_path_reference(
                    self.source, self.source_id, self.names, sorted(self.model_path_edges)))
            elif isinstance(path, dict):
                args['path'] = path['circle_sketch']
                args[CLOSED_BODY_PATH] = True
            else:
                args['path'] = path
                if args['layout'] == 'path_direction':
                    wire = next((wire for _, refs, wire in self.paths if refs == path), None)
                    if wire is not None and (len(wire.edges()) != 1
                                             or wire.edges()[0].geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE)):
                        args[PLANAR_BODY_PATH] = True
            if (start := self.number_input('start')) != 0.:
                options['path_start_percent'] = start
            if self.fields['symmetric_path'].isChecked() and not self._path_closed():
                options['symmetric_path'] = True
        return args

    def _show_fields(self):
        mode = self.current_layout
        for key in 'xyc':
            present = (key == 'c' and mode == 'circular') or (key in 'xy' and mode == 'rectangular')
            active = present and (key == 'c' or self.sizes[key][0].value() > 1)
            axis, picker = self.axis_controls[key], self.axis_pickers[key]
            self.form.setRowVisible(axis, active)
            self.form.setRowVisible(self.sizes[key][0], present)
            self.form.setRowVisible(picker, active and axis.currentData() == 'edge')
            if not active and self.pick_axis == key:
                self.pick_axis = None
            picker.set_selection(self.translate('Edge selected' if key in self.reference_edges else 'Select'),
                                 key in self.reference_edges, picking=self.pick_axis == key)
            if key != 'c':
                for widget in (self.length_modes[key], self.fields[key], self.fields['sym_' + key]):
                    self.form.setRowVisible(widget, active)
        round_mode = self.circular_mode.currentData()
        self.form.setRowVisible(self.circular_mode, mode == 'circular')
        self.form.setRowVisible(self.fields['angle'], mode == 'circular' and round_mode != 'full')
        self.form.setRowVisible(self.fields['reverse_circle'], mode == 'circular' and round_mode == 'full')
        for key in 'xyz':
            self.form.setRowVisible(self.fields['center_' + key], mode == 'circular'
                                    and self.axis_controls['c'].currentData() in tuple('XYZ'))
        for widget in (self.path, self.sizes['p'][0], self.path_mode, self.orientation,
                       self.fields['start'], self.fields['reverse_path'], self.fields['symmetric_path']):
            self.form.setRowVisible(widget, mode == 'path')
        self.form.setRowVisible(self.fields['path_distance'], mode == 'path' and self.path_mode.currentData() != 'full_path')
        model = mode == 'path' and self.path.currentData() == 'model'
        if not model and self.pick_axis == 'path':
            self.pick_axis = None
        self.form.setRowVisible(self.path_edges, model)
        self.path_edges.set_selection(self.translate('{count} model edges selected').format(count=len(self.model_path_edges)),
                                      bool(self.saved_model_path or self.model_path_edges), picking=self.pick_axis == 'path')
        self.fields['symmetric_path'].setEnabled(not self._path_closed())

    def change_slot(self, item):
        key = item.data(QtCore.Qt.UserRole)
        disabled = self.suppression[self.current_layout]
        if item.checkState() == QtCore.Qt.Checked:
            disabled.discard(key)
        else:
            disabled.add(key)
        self.queue_refresh()

    def _show_slots(self, slots):
        keys = [key for key, _ in slots]
        disabled = self.suppression[self.current_layout]
        with QtCore.QSignalBlocker(self.slots):
            if [self.slots.item(i).data(QtCore.Qt.UserRole) for i in range(self.slots.count())] != keys:
                self.slots.clear()
                for key in keys:
                    item = QtWidgets.QListWidgetItem('X {} · Y {}'.format(*key.split(',')) if ',' in key else key)
                    item.setData(QtCore.Qt.UserRole, key)
                    item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
                    self.slots.addItem(item)
            for i, key in enumerate(keys):
                self.slots.item(i).setCheckState(QtCore.Qt.Unchecked if key in disabled else QtCore.Qt.Checked)

    def _slot_hit(self):
        renderer = self.manager.plotter.renderer
        x, y = self.manager.plotter.iren.get_event_position()
        hits = []
        for slot, pos in self.slot_points.items():
            renderer.SetWorldPoint(*pos, 1.)
            renderer.WorldToDisplay()
            sx, sy, depth = renderer.GetDisplayPoint()
            distance = (x - sx)**2 + (y - sy)**2
            if 0. <= depth <= 1. and distance <= 14.**2:
                hits.append((distance, slot))
        hits.sort()
        if len(hits) > 1 and hits[1][0] - hits[0][0] < 4.:
            self.message.setText(self.translate('Instance markers overlap here. Use the instance list instead.'))
            return None
        return hits[0][1] if hits else None

    def scene_click(self):
        key = self.pick_axis
        if key is None:
            if self.canvas_slots.isChecked() and (slot := self._slot_hit()) is not None:
                self.suppression[self.current_layout].symmetric_difference_update({slot})
                self.queue_refresh()
            return
        if self.input_actor is None:
            return
        face, _ = self.manager._get_face_under_mouse(self.input_actor)
        if not 0 <= face < len(self.faces):
            return
        owner = body_index_for_face(self.source, face)
        if owner is None or self.names[owner] in self.hidden:
            return
        local = self.faces[face].edges()
        if key == 'path':
            choices = [i for i, edge in enumerate(self.edges) if self._allows_model_path_edge(edge)
                       and any(edge.is_same(current) for current in local)]
            index = self.manager._nearest_edge(self.edges, choices)
            if index is None:
                self.message.setText(self.translate('Click closer to a supported model path edge.'))
                return
            self.model_path_edges.symmetric_difference_update({index})
            self.saved_model_path = None
            self.queue_refresh()
            return
        types = (cad.GeomType.LINE, cad.GeomType.CIRCLE) if key == 'c' else (cad.GeomType.LINE,)
        choices = [i for i, edge in enumerate(self.edges) if edge.geom_type in types
                   and any(edge.is_same(candidate) for candidate in local)]
        index = self.manager._nearest_edge(self.edges, choices)
        if index is None:
            self.message.setText(self.translate('Click closer to a straight or circular edge.' if key == 'c'
                                                else 'Click closer to a straight edge.'))
            return
        try:
            reference = make_reference(self.source_id, self.source, 'edge', index, self.names, body_frame=True)
            kind = 'circular_edge' if self.edges[index].geom_type == cad.GeomType.CIRCLE else 'edge'
            self.reference_edges[key] = {'kind': kind, 'reference': reference}
        except ValueError as exc:
            self.message.setText(self.translate(str(exc)))
            return
        self.pick_axis = None
        self.queue_refresh()

    def _marker_geometry(self, changes, slots, disabled):
        if not self.canvas_slots.isChecked():
            return
        center = changes[0].regions[0].bounding_box().center()
        self.slot_points = {key: tuple((pose * cad.Pos(*center)).position) for key, pose in slots}
        for suppressed, color in ((False, '#81e9a1'), (True, '#9ca7ab')):
            positions = [pos for key, pos in self.slot_points.items() if (key in disabled) == suppressed]
            if positions:
                self.overlays.append(self.manager._highlight_geometry(pv.PolyData(np.asarray(positions)), color, size=13))

    def _clear_overlay(self):
        for actor in self.overlays:
            self.manager.highlight_renderer.RemoveActor(actor)
        self.overlays.clear()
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
        self.active_feature = self.result_shape = None
        self.scope.clear()
        self.ok.setEnabled(False)
        self._show_fields()
        if self.pick_axis == 'path':
            for index in sorted(self.model_path_edges):
                self.overlays.append(self.manager.draw_sketch_edge(self.edges[index], '#e6ab54', 4, pickable=False))
        mode = self.calculation.currentData()
        explanation = {
            'adjust': 'Adjust: recalculate supported holes and one-sided Extrudes at each position.',
            'optimized': 'Optimized: batch copied faces on complete planar contacts, in Timeline order.',
            'identical': 'Identical: repeat only the selected operations, in their original Timeline order.',
        }
        self.explanation.setText(self.translate(explanation[mode]))
        layout_available = False
        try:
            steps = tuple(self.selected_steps())
            if steps != self.review_key:
                self.reviewed = review_sequence(self.features, steps, self.results, self.prefix.body_names)
                self.review_key = steps
            reviewed = self.reviewed
            target = reviewed[0].solid_name
            if target in self.hidden:
                raise ValueError('Show the target body before patterning its operations.')
            owner = resolve_solid_body_reference(target, self.bodies, self.names)
            self.scope.setText(self.translate('Body {body}').format(body=owner + 1))
            placement = self.placement()
            spec = {'mode': mode, 'target': target, 'steps': [item.record() for item in reviewed],
                    'placement': placement}
            if mode == 'adjust':
                selected = [step for step in self.features if step.id in steps]
                if any(step.parameters.get('through_all') or step.parameters.get('extent') == 'all'
                       for step in selected):
                    spec[ADJUST_STRATEGY] = NATIVE_ENDS
                elif len(selected) > 1 or any(step.kind == 'extrude' or step.kind == 'hole' and (
                        step.parameters.get('hole_kind', 'simple') != 'simple' or step.parameters.get('centers'))
                        for step in selected):
                    spec[ADJUST_STRATEGY] = PLANAR_LIMITS
            if self.current_layout == 'path':
                wire = (native_pattern_wire(placement[MODEL_BODY_PATH], placement['reverse'], self.results,
                                            {self.source_id: self.names})[0] if MODEL_BODY_PATH in placement
                        else open_path(placement['path'], self.results, placement['reverse'],
                                       closed_circle=placement.get(CLOSED_BODY_PATH, False)))
                points = np.asarray([tuple(wire.position_at(t)) for t in np.linspace(0., 1., 97)])
                self.overlays.append(self.manager._highlight_geometry(pv.lines_from_points(points), '#e6ab54', width=3))
            slots, _ = ordered_slots(spec, self.source, self.source_id, self.names, self.results,
                                     self.read_numeric, self.read_count, editing_slots=True)
            self._show_slots(slots)
            layout_available = True
            disabled = self.suppression[self.current_layout] & {key for key, _ in slots}
            if disabled:
                placement[BODY_PATTERN_OPTIONS]['suppressed_slots'] = sorted(disabled)
            self._marker_geometry(reviewed, slots, disabled)
            copies = [(key, location) for key, location in slots if key not in disabled]
            if not copies:
                raise ValueError('Keep at least one pattern instance besides the original.')
            if spec != self.preview_key:
                self.preview_geometry = apply_reviewed_pattern(self.source, owner, spec, reviewed, copies,
                                                               self.features, self.results, self.prefix.body_names,
                                                               self.read_numeric)
                self.preview_key, self.preview_mesh = spec, None
            if self.preview.isChecked():
                if self.preview_mesh is None:
                    self.preview_mesh = b123d_to_pro_mesh(self.preview_geometry.solids()[owner], .025, .16)
                if self.input_actor is not None:
                    self.input_actor.GetProperty().SetOpacity(min(.28, self.input_opacity))
                self.preview_actor = self.manager.plotter.add_mesh(self.preview_mesh, name='ordered_feature_pattern_preview',
                    color='#54b6ca', opacity=.66, pickable=False, reset_camera=False, render=False)
            self.active_feature = replace(self.feature, parameters={ORDERED_FIELD: spec})
            self.result_shape = self.preview_geometry
            self.message.setText(self.translate('{steps} operations · {count} enabled instances').format(
                steps=len(reviewed), count=len(copies)))
            self.ok.setEnabled(self.pick_axis is None)
        except (ValueError, KeyError, RuntimeError) as exc:
            if not layout_available:
                self._show_slots(())
            self.message.setText(self.translate(str(exc)))
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()

    def accept(self):
        if self.timer.isActive():
            self.refresh()
        if not self.ok.isEnabled() or self.active_feature is None:
            return
        try:
            if self.manager.parametric_graph is not self.graph:
                raise ValueError('The model changed. Reopen Feature Pattern.')
            feature = self.active_feature
            if self.editing:
                self.candidate = self.graph if feature == self.editing else self.graph.replacing(feature)
            else:
                self.candidate = self.graph.inserting(len(self.graph.features), [feature])
            if feature.id not in self.candidate.results:
                raise ValueError(self.candidate.blocked.get(feature.id, 'Feature Pattern failed to rebuild.'))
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
