"""Transactional Rectangular, Circular and Path patterns of whole solid bodies."""
from dataclasses import replace
from math import isclose

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.extrude_handle import create_operation_handles
from UI.main.operation_fields import SelectionInput, compact_form
from UI.main.timeline_preview import TimelinePreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.body_pattern import (BODY_PATTERN_OPTIONS, CLOSED_BODY_PATH, MODEL_BODY_PATH, PLANAR_BODY_PATH, body_pattern_slots,
                                   body_rotation_axis, build_body_pattern)
from UI.model.body_visibility import resolve_body_targets, solid_body_reference
from UI.model.component_spatial_pattern import native_pattern_wire, spatial_path_reference
from UI.model.plane_along_path import NATIVE_PATH_TYPES
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature
from UI.model.geometry_references import make_reference, resolve_reference
from UI.model.path_pattern import PATH_DIRECTION_PATTERN_KIND, eligible_sketch_paths, open_path
from UI.model.pattern_axis import pattern_direction
from UI.model.transforms import MAX_PATTERN_BODIES, body_index_for_face


TITLES = {'rectangular': 'Rectangular pattern', 'circular': 'Circular pattern', 'path': 'Pattern on Path'}
KINDS = {'rectangular': 'rectangular_pattern', 'circular': 'circular_pattern', 'path': 'path_pattern'}


def path_fraction_at_cursor(wire, renderer, cursor, *, hit_radius=14.):
    """Project the exact arc-length path; refine the closest sampled screen segment."""
    target = np.asarray(cursor, dtype=float)

    def project(fraction):
        renderer.SetWorldPoint(*wire.position_at(float(fraction) * wire.length, cad.PositionMode.LENGTH), 1.)
        renderer.WorldToDisplay()
        return np.asarray(renderer.GetDisplayPoint(), dtype=float)

    samples = np.linspace(0., 1., 97)
    points = np.asarray([project(fraction) for fraction in samples])
    starts, ends = points[:-1], points[1:]
    delta = ends[:, :2] - starts[:, :2]
    length_squared = np.sum(delta**2, axis=1)
    usable = (length_squared > 1.e-10) & np.all(np.isfinite(starts), axis=1) & np.all(np.isfinite(ends), axis=1)
    usable &= (starts[:, 2] >= 0.) & (starts[:, 2] <= 1.) & (ends[:, 2] >= 0.) & (ends[:, 2] <= 1.)
    fractions = np.divide(np.sum((target - starts[:, :2]) * delta, axis=1), length_squared,
                          out=np.zeros_like(length_squared), where=usable).clip(0., 1.)
    errors = np.sum((starts[:, :2] + delta * fractions[:, None] - target)**2, axis=1)
    errors[~usable] = np.inf
    index = int(np.argmin(errors))
    if errors[index] > (hit_radius + 1.)**2:
        return None
    # More than one distant branch can project to one pixel. Avoid picking
    # an arbitrary station in that case; numeric entry is always available.
    if any(error <= errors[index] + 1. and abs(other - index) > 3 for other, error in enumerate(errors)):
        return None
    a, b = samples[max(0, index-1)], samples[min(len(samples)-1, index+2)]

    def error_at(fraction):
        diff = project(fraction)[:2] - target
        return float(diff @ diff)

    ends = a, b
    for _ in range(20):
        lo, hi = a + (b-a)/3., b - (b-a)/3.
        if error_at(lo) < error_at(hi):
            b = hi
        else:
            a = lo
    exact = min((*ends, (a+b)/2.), key=error_at)
    return float(exact) if error_at(exact) <= hit_radius**2 else None


class BodyPatternDialog(QtWidgets.QDialog):
    def __init__(self, manager, layout, parent=None, *, editing=None, hidden_body_ids=(), body_labels=None,
                 translate=None):
        super().__init__(parent)
        self.manager, self.layout_kind, self.editing = manager, layout, editing
        # The existing operation handle uses 'rectangular' for its extent factor.
        self.kind = 'path_pattern' if layout == 'path' else layout
        self.translate = translate if callable(translate) else lambda text: text
        tr = self.translate
        self.graph = manager.parametric_graph
        self.prefix = self.graph.before(editing.id) if editing else self.graph
        self.source_id = editing.input_id if editing else self.prefix.latest_solid_id
        self.source = self.prefix.results.get(self.source_id)
        if self.source is None or not hasattr(self.source, 'solids'):
            raise ValueError('Create a parametric solid before starting a body pattern.')
        self.bodies = list(self.source.solids())
        if not self.bodies:
            raise ValueError('Create a parametric solid before starting a body pattern.')
        self.names = self.prefix.body_names.get(self.source_id, (None,) * len(self.bodies))
        self.values = self.graph.values_for(editing.id if editing else None)
        self.feature = editing or Feature.create(TITLES[layout], KINDS[layout], {}, self.source_id)
        self.saved = saved = self.feature.parameters
        self.hidden = set(hidden_body_ids)
        self.faces = tuple(self.source.faces())
        self.edges = tuple(self.source.edges())
        self.edge_specs = {}
        self.body_labels = body_labels or {}
        self.pick_role = None
        self.inputs = {}
        self.count_inputs = {}
        self.modes, self.axis_choices, self.axis_buttons = {}, {}, {}
        self.slot_points, self.overlay = {}, []
        self.suppressed = set(saved.get(BODY_PATTERN_OPTIONS, {}).get('suppressed_slots', ()))
        self.active_feature = self.result_shape = self.candidate = None
        self.render_key = self.render_result = self.render_mesh = None
        self.handle = self.history = self.preview_actor = self.path_actor = self.start_actor = None
        self.path_wire = None
        self.available_axes = {}
        self.closed = False
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(90)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.update_preview)
        self.setWindowTitle(tr('Edit ' + TITLES[layout] if editing else 'Body Pattern'))
        self.setMinimumWidth(310)
        box = QtWidgets.QVBoxLayout(self)
        self.form = compact_form()
        box.addLayout(self.form)
        self.common_form = self.form
        self.pattern_type = QtWidgets.QComboBox()
        self.pattern_type.setObjectName('bodyPatternType')
        for choice in TITLES:
            self.pattern_type.addItem(tr(TITLES[choice]), choice)
        self.pattern_type.setCurrentIndex(self.pattern_type.findData(layout))
        self.pattern_type.setEnabled(editing is None)
        if editing:
            self.pattern_type.setToolTip(tr('An existing pattern keeps its type to preserve dependent geometry identities.'))
        self.form.addRow(tr('Type'), self.pattern_type)

        selected = self._initial_selection()
        self.body_picker = QtWidgets.QListWidget()
        self.body_picker.setAccessibleName(tr('Bodies to Pattern'))
        self.body_picker.setMaximumHeight(103)
        for i, name in enumerate(self.names):
            text = self.body_labels.get(name) or tr('Body {body}').format(body=i+1)
            item = QtWidgets.QListWidgetItem(text)
            item.setData(QtCore.Qt.UserRole, i)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Checked if i in selected else QtCore.Qt.Unchecked)
            if name in self.hidden and i not in selected:
                item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEnabled)
                item.setToolTip(tr('Show this body in the Browser before selecting it.'))
            self.body_picker.addItem(item)
        self.form.addRow(tr('Bodies to Pattern'), self.body_picker)
        self.body_picker.itemChanged.connect(self.queue_refresh)
        self.change_bodies = SelectionInput(tr('pattern bodies'), lambda: self.toggle_pick('bodies'),
                                            self.clear_bodies)
        self.form.addRow(self.change_bodies)

        # The body selection and preview controls are shared; each mode has
        # its own fields, references and disabled-instance keys. Pages are
        # built before docking so the host can configure all compact widgets.
        self.layout_pages = {}
        authored_feature = self.feature
        for choice in (TITLES if editing is None else (layout,)):
            self._build_layout_page(choice, authored_feature)
        self._restore_layout_page(layout)

        self.canvas_slots = QtWidgets.QCheckBox(tr('Show instance markers'))
        self.canvas_slots.setToolTip(tr('Click a green or grey instance marker to include or suppress it.'))
        self.canvas_slots.toggled.connect(self.queue_refresh)
        self.form.addRow(self.canvas_slots)
        self.slot_list = QtWidgets.QListWidget()
        self.slot_list.setAccessibleName(tr('Pattern instances'))
        self.slot_list.setMaximumHeight(100)
        self.slot_list.itemChanged.connect(self.change_slot)
        self.form.addRow(tr('Pattern instances'), self.slot_list)
        self.preview = QtWidgets.QCheckBox(tr('Preview'))
        self.preview.setChecked(True)
        self.preview.toggled.connect(self.queue_refresh)
        self.form.addRow(self.preview)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setAccessibleName(tr('Body Pattern status'))
        self.form.addRow(self.message)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        box.addWidget(buttons)
        self.buttons = buttons

        self.input_actor = manager.plotter.actors.get('main_part')
        self.finished.connect(self.cleanup)
        try:
            if editing:
                self.history = TimelinePreview(manager)
                self.history.show_solid(self.source_id, pickable=True)
                self.input_actor = self.history.actor
            self.update_preview()
        except BaseException:
            self.cleanup()
            raise
        self._open_layout_handles()
        self.pattern_type.currentIndexChanged.connect(self.change_layout_type)

    _LAYOUT_COMMON = ('form', 'feature', 'saved', 'inputs', 'count_inputs',
                      'modes', 'axis_choices', 'axis_buttons', 'edge_specs', 'suppressed')
    _LAYOUT_FIELDS = {
        'rectangular': (),
        'circular': ('circular_direction', '_circle_mode', 'reverse_full'),
        'path': ('paths', 'model_path_edges', 'saved_model_path', 'path_picker', 'pick_model_path',
                 'path_length', 'path_distribution', 'pick_start', 'symmetric_path', 'reverse_path',
                 'path_orientation'),
    }

    def _build_layout_page(self, layout, authored_feature):
        self.layout_kind = layout
        self.feature = (authored_feature if self.editing else
                        replace(authored_feature, name=TITLES[layout], kind=KINDS[layout], parameters={}))
        self.saved = saved = self.feature.parameters
        tr = self.translate
        self.inputs, self.count_inputs, self.modes = {}, {}, {}
        self.axis_choices, self.axis_buttons, self.edge_specs = {}, {}, {}
        self.suppressed = set(saved.get(BODY_PATTERN_OPTIONS, {}).get('suppressed_slots', ()))
        page = QtWidgets.QWidget()
        self.form = compact_form()
        self.form.setContentsMargins(0, 0, 0, 0)
        page.setLayout(self.form)
        self.common_form.addRow(page)
        if layout == 'rectangular':
            for key, default_count in (('x', 2), ('y', 1)):
                self.make_axis(key, f'Direction {key.upper()}', saved.get('direction_' + key, key.upper()))
                self.make_count(key, 'count_' + key, 'Total count ' + key.upper(), default_count, 1)
                distribution = 'extent' if 'extent_' + key in saved else 'spacing'
                self.modes[key] = combo = self.combo('Distribution ' + key.upper(), (
                    ('Spacing', 'spacing'), ('Extent', 'extent')), distribution, connect=False)
                combo.setProperty('lastMode', distribution)
                self.number(key, f'Distance {key.upper()}', saved.get(distribution + '_' + key, 20.))
                symmetric = QtWidgets.QCheckBox(tr('Symmetric ' + key.upper()))
                symmetric.setChecked(saved.get('symmetric_' + key, False))
                symmetric.toggled.connect(self.queue_refresh)
                self.inputs['symmetric_' + key] = symmetric
                self.form.addRow(symmetric)
                combo.currentIndexChanged.connect(lambda _index, key=key: self.convert_rectangular_distance(key))
        elif layout == 'circular':
            raw_angle = saved.get('angle', 360.)
            full = isclose(abs(self.number_value(raw_angle)), 360., rel_tol=0., abs_tol=.0036)
            distribution = saved.get(BODY_PATTERN_OPTIONS, {}).get('circular_distribution', 'full' if full else 'partial')
            self.circular_direction = self.combo('Distribution',
                (('Full', 'full'), ('Partial', 'partial'), ('Symmetric', 'symmetric')), distribution, connect=False)
            self._circle_mode = self.circular_direction.currentData()
            self.make_axis('c', 'Rotation Axis', saved.get('axis_selection', saved.get('axis', 'Z')))
            self.make_count('c', 'count', 'Total count', 4, 2)
            self.number('angle', 'Total angle (°)', raw_angle, angle=True)
            self.reverse_full = QtWidgets.QCheckBox(tr('Reverse direction'))
            self.reverse_full.setChecked(self.number_value(raw_angle) < 0.)
            self.reverse_full.toggled.connect(self.queue_refresh)
            self.form.addRow(self.reverse_full)
            for key, center in zip('xyz', saved.get('center', (0., 0., 0.)), strict=True):
                self.number('center_' + key, 'Center ' + key.upper(), center)
            self.circular_direction.currentIndexChanged.connect(self.change_circular_distribution)
        else:
            self.paths = tuple(eligible_sketch_paths(self.prefix.features, self.prefix.results,
                                                       include_closed_circles=True))
            self.model_path_edges = set()
            self.saved_model_path = saved.get(MODEL_BODY_PATH)
            preselected = getattr(self.manager, 'selected_edge_indices', ()) if self.editing is None else ()
            self.model_path_edges.update(i for i in preselected if type(i) is int and 0 <= i < len(self.edges)
                                         and self._allows_model_path_edge(self.edges[i]))
            if self.saved_model_path:
                try:
                    refs = next(iter(self.saved_model_path.values()))
                    self.model_path_edges.update(resolve_reference(ref, self.source, self.source_id, body_names=self.names)
                                                  for ref in refs[:-1])
                except (ValueError, StopIteration):
                    self.model_path_edges.clear()
            initial = ('model' if self.saved_model_path or self.model_path_edges else
                       {'circle_sketch': saved['path']} if saved.get(CLOSED_BODY_PATH) is True else saved.get('path'))
            self.path_picker = self.combo('Pattern path', [('Choose a pattern path', None),
                *((label, {'circle_sketch': refs} if wire.is_closed else refs) for label, refs, wire in self.paths),
                ('Model edges', 'model')], initial)
            self.path_picker.setObjectName('bodyPatternPathSource')
            self.pick_model_path = SelectionInput(tr('model path edges'), lambda: self.toggle_pick('model_path'),
                                                  self.clear_model_path)
            self.form.addRow(self.pick_model_path)
            self.path_length = QtWidgets.QLabel()
            self.form.addRow(tr('Path length'), self.path_length)
            self.make_count('p', 'count', 'Total count', 3, 2)
            self.path_distribution = self.combo('Distribution',
                (('Full path', 'full_path'), ('Spacing', 'spacing'), ('Extent', 'extent')),
                saved.get('path_distribution', 'full_path'))
            distance = saved.get('distance', 10.)
            self.number('distance', 'Distance', distance if self.number_value(distance) > 0 else 10.)
            path_options = saved.get(BODY_PATTERN_OPTIONS, {})
            self.number('path_start', 'Start Point', path_options.get('path_start_percent', 0.), percent=True)
            self.pick_start = QtWidgets.QPushButton(tr('Pick Start Point on Path'))
            self.pick_start.clicked.connect(lambda: self.toggle_pick('path_start'))
            self.form.addRow(self.pick_start)
            self.symmetric_path = QtWidgets.QCheckBox(tr('Symmetric'))
            self.symmetric_path.setChecked(path_options.get('symmetric_path', False))
            self.symmetric_path.toggled.connect(self.change_path_symmetry)
            self.form.addRow(self.symmetric_path)
            self.reverse_path = QtWidgets.QCheckBox(tr('Reverse path'))
            self.reverse_path.setChecked(saved.get('reverse', False))
            self.reverse_path.toggled.connect(self.queue_refresh)
            self.form.addRow(self.reverse_path)
            self.path_orientation = self.combo('Orientation',
                (('Identical', 'path_pattern'), ('Path Direction', PATH_DIRECTION_PATTERN_KIND)), self.feature.kind)
            self.path_orientation.setToolTip(tr('Path Direction follows the tangent at each reviewed station.'))

        state = self._capture_layout_state()
        self.layout_pages[layout] = (page, state)

    def _capture_layout_state(self):
        return {key: getattr(self, key) for key in (*self._LAYOUT_COMMON, *self._LAYOUT_FIELDS[self.layout_kind])}

    def _restore_layout_page(self, layout):
        self.layout_kind = layout
        self.kind = KINDS[layout] if layout == 'path' else layout
        for key, (page, state) in self.layout_pages.items():
            self.common_form.setRowVisible(page, key == layout)
            if key == layout:
                self.__dict__.update(state)
        self.layout_form = self.form
        self.form = self.common_form

    def _open_layout_handles(self):
        if self.layout_kind == 'path':
            return
        specs = ([(self.inputs[key], key.upper(), False) for key in 'xy'] if self.layout_kind == 'rectangular'
                 else [(self.inputs['angle'], 'pattern', True)])
        try:
            self.handle = create_operation_handles(self, specs)
        except (AttributeError, RuntimeError, ValueError):
            # A backend without manipulators still supports numeric editing.
            self.handle = None

    def change_layout_type(self, *_):
        layout = self.pattern_type.currentData()
        if self.closed or layout == self.layout_kind:
            return
        if self.editing or layout not in self.layout_pages:
            with QtCore.QSignalBlocker(self.pattern_type):
                self.pattern_type.setCurrentIndex(self.pattern_type.findData(self.layout_kind))
            return
        # Stop any queued preview and dispose the old handle BEFORE changing
        # the active numeric or axis fields. No old edge pick may leak into
        # the new mode, including a late viewport click.
        self.timer.stop()
        self.ok.setEnabled(False)
        self.pick_role = None
        if self.handle is not None:
            self.handle.close()
            self.handle = None
        self._erase_overlay()
        self.available_axes.clear()
        self.active_feature = self.result_shape = None
        self.render_key = self.render_result = self.render_mesh = None
        self.form = self.layout_form
        self.layout_pages[self.layout_kind][1].update(self._capture_layout_state())
        self._restore_layout_page(layout)
        self.update_preview()
        self._open_layout_handles()

    def _initial_selection(self):
        if self.editing:
            if 'body_targets' in self.saved:
                return set(resolve_body_targets(self.saved['body_targets'], self.bodies, self.names))
            if 'body_face' in self.saved:
                index = resolve_reference(self.saved['body_face'], self.source, self.source_id, body_names=self.names)
                owner = body_index_for_face(self.source, index)
                if owner is None:
                    raise ValueError('The original pattern body is no longer available.')
                return {owner}
            return set(range(len(self.bodies)))
        faces = {*self.manager.selected_face_ids, self.manager.selected_face_id}
        active = {body_index_for_face(self.source, index) for index in faces}
        active.update(i for kind, i in self.manager.project_selection.keys() if kind == 'body')
        eligible = {i for i, name in enumerate(self.names) if name not in self.hidden}
        return active & eligible or (eligible if self.layout_kind != 'path' or len(eligible) == 1 else set())

    def combo(self, label, options, value, *, connect=True):
        field = QtWidgets.QComboBox()
        for name, key in options:
            field.addItem(self.translate(name), key)
        field.setCurrentIndex(max(0, field.findData(value)))
        self.form.addRow(self.translate(label), field)
        if connect:
            field.currentIndexChanged.connect(self.queue_refresh)
        return field

    def make_axis(self, key, label, original):
        if isinstance(original, dict) and original.get('kind') in ('edge', 'circular_edge'):
            self.edge_specs[key] = original
            original = 'edge'
        options = [(label, label) for label in 'XYZ']
        options.append(('Straight or circular edge' if key == 'c' else 'Straight edge', 'edge'))
        for step in self.prefix.features:
            if isinstance(self.prefix.results.get(step.id), cad.Axis):
                options.append((step.name, {'kind': 'datum_axis', 'feature_id': step.id}))
        if not any(original == choice for _, choice in options):
            options.append(('Unavailable construction axis', original))
        field = self.axis_choices[key] = self.combo(label, options, original, connect=False)
        field.currentIndexChanged.connect(lambda _index: self.change_axis(key))
        button = self.axis_buttons[key] = SelectionInput(self.translate('pattern axis'),
            lambda: self.toggle_pick(key), lambda: self.clear_axis(key))
        self.form.addRow(button)

    def number(self, key, label, value, *, angle=False, percent=False):
        field = self.inputs[key] = ExpressionSpinBox()
        field.setDecimals(8)
        field.setRange(0. if percent else -360. if angle else -1.e8, 100. if percent else 360. if angle else 1.e8)
        if percent:
            field.setSuffix('%')
        elif angle:
            field.setSuffix('°')
        else:
            field.set_length_unit(self.manager.document_units)
        field.load_parameter(value, self.values)
        field.valueChanged.connect(self.queue_refresh)
        field.editingFinished.connect(self.queue_refresh)
        self.form.addRow(self.translate(label), field)

    def make_count(self, tag, field_name, label, default, minimum):
        field = QtWidgets.QSpinBox()
        field.setRange(minimum, MAX_PATTERN_BODIES)
        authored = self.saved.get(field_name, default)
        value = self.count_value(authored)
        field.setValue(value)
        self.count_inputs[tag] = (field, authored, value)
        field.valueChanged.connect(self.queue_refresh)
        self.form.addRow(self.translate(label), field)

    def read_count(self, tag):
        field, authored, initial = self.count_inputs[tag]
        return authored if field.value() == initial else field.value()

    def number_value(self, value):
        return evaluate_expression(str(value), self.values)

    def count_value(self, value):
        numeric = self.number_value(value)
        if not numeric.is_integer() or not 1 <= numeric <= MAX_PATTERN_BODIES:
            raise ValueError(f'Choose a whole number from 1 to {MAX_PATTERN_BODIES}.')
        return int(numeric)

    def read_number(self, key):
        field = self.inputs[key]
        return field.stored_expression() or field.value()

    def convert_rectangular_distance(self, key):
        if self.layout_kind != 'rectangular':
            return
        combo = self.modes[key]
        new = combo.currentData()
        if new != combo.property('lastMode'):
            combo.setProperty('lastMode', new)
            divisions = max(1, self.count_inputs[key][0].value() - 1)
            raw = self.read_number(key)
            target = (f'({raw}) {"*" if new == "extent" else "/"} {divisions}' if isinstance(raw, str)
                      else raw * divisions if new == 'extent' else raw / divisions)
            with QtCore.QSignalBlocker(self.inputs[key]):
                self.inputs[key].load_parameter(target, self.values)
        self.queue_refresh()

    def change_circular_distribution(self, *_):
        if self.layout_kind != 'circular':
            return
        mode = self.circular_direction.currentData()
        if mode == 'full':
            self.reverse_full.setChecked(self.number_value(self.read_number('angle')) < 0.)
        elif self._circle_mode == 'full' and isclose(abs(self.number_value(self.read_number('angle'))), 360.):
            self.inputs['angle'].load_parameter(-180. if self.reverse_full.isChecked() else 180., self.values)
        self._circle_mode = mode
        self.queue_refresh()

    def change_path_symmetry(self, enabled):
        if self.layout_kind != 'path':
            return
        if enabled and self.inputs['path_start'].value() == 0.:
            self.inputs['path_start'].setValue(50.)
        count = self.count_inputs['p'][0]
        if enabled and count.value() % 2 == 0:
            count.setValue(count.value() + 1 if count.value() < count.maximum() else count.value() - 1)
        self.queue_refresh()

    def change_axis(self, key):
        if key not in self.axis_choices:
            return
        if self.axis_choices[key].currentData() == 'edge' and key not in self.edge_specs:
            self.pick_role = key
        elif self.pick_role == key:
            self.pick_role = None
        self.queue_refresh()

    def toggle_pick(self, role):
        self.pick_role = None if self.pick_role == role else role
        self.queue_refresh()

    def clear_axis(self, key):
        self.edge_specs.pop(key, None)
        self.pick_role = key
        self.queue_refresh()

    def clear_bodies(self):
        with QtCore.QSignalBlocker(self.body_picker):
            for i in range(self.body_picker.count()):
                item = self.body_picker.item(i)
                if item.flags() & QtCore.Qt.ItemIsEnabled:
                    item.setCheckState(QtCore.Qt.Unchecked)
        self.pick_role = 'bodies'
        self.queue_refresh()

    def selected_indices(self):
        return [i for i in range(self.body_picker.count())
                if self.body_picker.item(i).checkState() == QtCore.Qt.Checked]

    def _axis(self, key):
        choice = self.axis_choices[key].currentData()
        if choice == 'edge':
            if key not in self.edge_specs:
                raise ValueError('Select a straight edge or construction axis.')
            return self.edge_specs[key]
        return choice

    def parameters(self, indices):
        options = {}
        args = {BODY_PATTERN_OPTIONS: options}
        kind = self.feature.kind
        if self.layout_kind != 'path':
            kind = KINDS[self.layout_kind]
        args['body_targets'] = [solid_body_reference(self.bodies, self.names, i) for i in indices]
        if self.layout_kind == 'rectangular':
            for tag in 'xy':
                distribution = self.modes[tag].currentData()
                args.update({'count_' + tag: self.read_count(tag), distribution + '_' + tag: self.read_number(tag)})
                choice = self._axis(tag) if self.count_inputs[tag][0].value() > 1 else (
                    self.edge_specs.get(tag, tag.upper()) if self.axis_choices[tag].currentData() == 'edge'
                    else self.axis_choices[tag].currentData())
                if choice != tag.upper():
                    args['direction_' + tag] = choice
                if self.inputs['symmetric_' + tag].isChecked():
                    args['symmetric_' + tag] = True
        elif self.layout_kind == 'circular':
            mode = self.circular_direction.currentData()
            args.update(count=self.read_count('c'), angle=(-360. if self.reverse_full.isChecked() else 360.)
                        if mode == 'full' else self.read_number('angle'))
            axis = self._axis('c')
            if isinstance(axis, str):
                args.update(axis=axis, center=[self.read_number('center_' + tag) for tag in 'xyz'])
            else:
                args['axis_selection'] = axis
            options['circular_distribution'] = mode
        else:
            kind = self.path_orientation.currentData()
            mode = self.path_distribution.currentData()
            path = self.path_picker.currentData()
            if path is None:
                raise ValueError('Choose a sketch path or select model edges for the body pattern.')
            if path == 'model':
                path = (self.saved_model_path or spatial_path_reference(self.source, self.source_id, self.names,
                                                                       sorted(self.model_path_edges)))
                args[MODEL_BODY_PATH] = path
            elif isinstance(path, dict):
                args['path'] = path['circle_sketch']
                args[CLOSED_BODY_PATH] = True
            else:
                args['path'] = path
                if kind == PATH_DIRECTION_PATTERN_KIND:
                    wire = next((wire for _, refs, wire in self.paths if refs == path), None)
                    if wire is not None and (len(wire.edges()) != 1
                                             or wire.edges()[0].geom_type not in (cad.GeomType.LINE, cad.GeomType.CIRCLE)):
                        args[PLANAR_BODY_PATH] = True
            args.update(count=self.read_count('p'), reverse=self.reverse_path.isChecked(),
                        path_distribution=mode, distance=self.saved.get('distance', 0.) if mode == 'full_path'
                        else self.read_number('distance'))
            if (start := self.read_number('path_start')) != 0.:
                options['path_start_percent'] = start
            if self.symmetric_path.isChecked() and not self._path_shape_is_closed():
                options['symmetric_path'] = True
        return kind, args

    def change_slot(self, item):
        key = item.data(QtCore.Qt.UserRole)
        if item.checkState() == QtCore.Qt.Checked:
            self.suppressed.discard(key)
        else:
            self.suppressed.add(key)
        self.queue_refresh()

    def _show_slots(self, slots):
        keys = [key for key, _ in slots]
        # Never destroy the active row or scroll position on a checkbox change.
        with QtCore.QSignalBlocker(self.slot_list):
            current = [self.slot_list.item(i).data(QtCore.Qt.UserRole) for i in range(self.slot_list.count())]
            if keys != current:
                self.slot_list.clear()
                for key in keys:
                    label = key
                    if ',' in key:
                        x, y = key.split(',')
                        label = f'X {x} · Y {y}'
                    item = QtWidgets.QListWidgetItem(label)
                    item.setData(QtCore.Qt.UserRole, key)
                    item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
                    self.slot_list.addItem(item)
            for i, key in enumerate(keys):
                self.slot_list.item(i).setCheckState(QtCore.Qt.Unchecked if key in self.suppressed else QtCore.Qt.Checked)

    def cancel_geometry_pick(self):
        if self.pick_role is None:
            return False
        self.pick_role = None
        self.queue_refresh()
        return True

    def _marker_hit(self):
        x, y = self.manager.plotter.iren.get_event_position()
        renderer = self.manager.plotter.renderer
        distances = []
        for slot, point in self.slot_points.items():
            renderer.SetWorldPoint(*point, 1.)
            renderer.WorldToDisplay()
            sx, sy, depth = renderer.GetDisplayPoint()
            squared = (x - sx)**2 + (y - sy)**2
            if 0. <= depth <= 1. and squared <= 14.**2:
                distances.append((squared, slot))
        distances.sort()
        if len(distances) > 1 and distances[1][0] - distances[0][0] < 4.:
            self.message.setText(self.translate('Instance markers overlap here. Use the instance list instead.'))
            return None
        return distances[0][1] if distances else None

    @staticmethod
    def _allows_model_path_edge(edge):
        return edge.geom_type in NATIVE_PATH_TYPES and (not edge.is_closed or edge.geom_type == cad.GeomType.CIRCLE)

    def _path_shape_is_closed(self):
        choice = self.path_picker.currentData()
        if choice != 'model':
            return isinstance(choice, dict)
        if self.saved_model_path:
            return 'circle' in self.saved_model_path
        return len(self.model_path_edges) == 1 and self.edges[next(iter(self.model_path_edges))].is_closed

    def clear_model_path(self):
        self.model_path_edges.clear()
        self.saved_model_path = None
        self.pick_role = 'model_path'
        self.queue_refresh()

    def _mark_model_path_edges(self):
        if self.pick_role != 'model_path':
            return
        for index in sorted(self.model_path_edges):
            edge = self.edges[index]
            self.overlay.append(self.manager.draw_sketch_edge(edge, '#e6ab54', 4, pickable=False))

    def pick_path_start_at_cursor(self):
        if self.path_wire is None:
            return False
        x, y = self.manager.plotter.iren.get_event_position()
        fraction = path_fraction_at_cursor(self.path_wire, self.manager.plotter.renderer, (x, y))
        if fraction is None:
            self.message.setText(self.translate('Click closer to the visible path.'))
            return False
        self.inputs['path_start'].setValue(round(fraction * 100., 2))
        return True

    def scene_click(self):
        role = self.pick_role
        if role == 'path_start':
            if self.pick_path_start_at_cursor():
                self.pick_role = None
                self.queue_refresh()
            return
        if role is None and self.canvas_slots.isChecked():
            if (key := self._marker_hit()) is not None:
                self.suppressed.symmetric_difference_update({key})
                self.queue_refresh()
            return
        if role is None or self.input_actor is None:
            return
        face, _ = self.manager._get_face_under_mouse(self.input_actor)
        if not 0 <= face < len(self.faces):
            return
        owner = body_index_for_face(self.source, face)
        if owner is None or self.names[owner] in self.hidden:
            return
        if role == 'bodies':
            item = self.body_picker.item(owner)
            item.setCheckState(QtCore.Qt.Unchecked if item.checkState() == QtCore.Qt.Checked else QtCore.Qt.Checked)
            return
        local = self.faces[face].edges()
        if role == 'model_path':
            candidates = [i for i, edge in enumerate(self.edges) if self._allows_model_path_edge(edge)
                          and any(edge.is_same(candidate) for candidate in local)]
            index = self.manager._nearest_edge(self.edges, candidates)
            if index is None:
                self.message.setText(self.translate('Click closer to a supported model path edge.'))
                return
            self.model_path_edges.symmetric_difference_update({index})
            self.saved_model_path = None
            self.queue_refresh()
            return
        types = (cad.GeomType.LINE, cad.GeomType.CIRCLE) if role == 'c' else (cad.GeomType.LINE,)
        candidates = [i for i, edge in enumerate(self.edges) if edge.geom_type in types
                      and any(edge.is_same(candidate) for candidate in local)]
        index = self.manager._nearest_edge(self.edges, candidates)
        if index is None:
            self.message.setText(self.translate('Click closer to a straight or circular edge.' if role == 'c'
                                                else 'Click closer to a straight edge.'))
            return
        try:
            ref = make_reference(self.source_id, self.source, 'edge', index, self.names, body_frame=True)
            kind = 'circular_edge' if self.edges[index].geom_type == cad.GeomType.CIRCLE else 'edge'
            self.edge_specs[role] = {'kind': kind, 'reference': ref}
        except ValueError as exc:
            self.message.setText(self.translate(str(exc)))
            return
        self.pick_role = None
        self.queue_refresh()

    def _sync_fields(self, indices):
        self.change_bodies.set_selection(self.translate('{count} bodies selected').format(count=len(indices)),
                                        bool(indices), picking=self.pick_role == 'bodies')
        for tag, axis in self.axis_choices.items():
            active = tag == 'c' or self.count_inputs[tag][0].value() > 1
            self.layout_form.setRowVisible(axis, active)
            button = self.axis_buttons[tag]
            button.set_selection(self.translate('Edge selected' if tag in self.edge_specs else 'Select'),
                                 tag in self.edge_specs, picking=self.pick_role == tag)
            self.layout_form.setRowVisible(button, active and axis.currentData() == 'edge')
            if not active and self.pick_role == tag:
                self.pick_role = None
        if self.layout_kind == 'rectangular':
            for tag in 'xy':
                active = self.count_inputs[tag][0].value() > 1
                for widget in (self.modes[tag], self.inputs[tag], self.inputs['symmetric_' + tag]):
                    self.layout_form.setRowVisible(widget, active)
                self.inputs[tag].setEnabled(active)
                label = self.layout_form.labelForField(self.inputs[tag])
                label.setText(self.translate(('Extent ' if self.modes[tag].currentData() == 'extent'
                                              else 'Spacing ') + tag.upper()))
        elif self.layout_kind == 'circular':
            full = self.circular_direction.currentData() == 'full'
            self.layout_form.setRowVisible(self.reverse_full, full)
            self.layout_form.setRowVisible(self.inputs['angle'], not full)
            self.inputs['angle'].setEnabled(not full)
            for tag in 'xyz':
                self.layout_form.setRowVisible(self.inputs['center_' + tag], self.axis_choices['c'].currentData() in tuple('XYZ'))
        else:
            self.layout_form.setRowVisible(self.inputs['distance'], self.path_distribution.currentData() != 'full_path')
            self.path_length.setText('')
            model = self.path_picker.currentData() == 'model'
            if not model and self.pick_role == 'model_path':
                self.pick_role = None
            self.layout_form.setRowVisible(self.pick_model_path, model)
            self.pick_model_path.set_selection(self.translate('{count} model edges selected').format(count=len(self.model_path_edges)),
                                               bool(self.saved_model_path or self.model_path_edges),
                                               picking=self.pick_role == 'model_path')
            has_path = self.path_picker.currentData() is not None and (
                not model or bool(self.saved_model_path or self.model_path_edges))
            self.symmetric_path.setEnabled(not self._path_shape_is_closed())
            self.pick_start.setEnabled(has_path)
            self.pick_start.setText(self.translate('Click the path…' if self.pick_role == 'path_start'
                                                   else 'Pick Start Point on Path'))
            if not has_path and self.pick_role == 'path_start':
                self.pick_role = None

    def request_preview(self, *_):
        self.queue_refresh()

    def queue_refresh(self, *_):
        if self.closed:
            return
        self.ok.setEnabled(False)
        self.timer.start()

    def operation_handle_available(self):
        return self.pick_role is None and self.active_feature is not None and not self.canvas_slots.isChecked()

    def operation_handle_frame(self, axis):
        return self.available_axes[axis]

    def rectangular_handle_distance_factor(self, axis):
        code = axis.lower()
        return .5 if self.modes[code].currentData() == 'extent' and self.inputs['symmetric_' + code].isChecked() else 1.

    def _handle_frames(self, args, indices):
        src = (self.source, self.source_id, self.names, self.prefix.results)
        if self.layout_kind == 'rectangular':
            center = tuple(self.bodies[indices[0]].bounding_box().center())
            self.available_axes = {tag.upper(): (center, pattern_direction(args.get('direction_' + tag, tag.upper()), *src))
                for tag in 'xy' if self.count_inputs[tag][0].value() > 1}
        elif self.layout_kind == 'circular':
            if 'axis_selection' in args:
                axis = body_rotation_axis(args['axis_selection'], *src)
                self.available_axes = {'pattern': (tuple(axis.position), tuple(axis.direction))}
            else:
                self.available_axes = {'pattern': (tuple(map(self.number_value, args['center'])),
                    pattern_direction(args['axis'], *src))}

    def _erase_overlay(self):
        for actor in self.overlay:
            self.manager.highlight_renderer.RemoveActor(actor)
        self.overlay.clear()
        self.slot_points.clear()
        self.path_actor = self.start_actor = self.path_wire = None
        if self.preview_actor is not None:
            self.manager.plotter.remove_actor(self.preview_actor, render=False)
            self.preview_actor = None

    def _show_markers(self, slots, seed):
        if not self.canvas_slots.isChecked():
            return
        location = seed.bounding_box().center()
        self.slot_points = {key: tuple((pose * cad.Pos(*location)).position) for key, pose in slots}
        for disabled, color in ((False, '#81e9a1'), (True, '#9ca7ab')):
            positions = [pos for key, pos in self.slot_points.items() if (key in self.suppressed) == disabled]
            if positions:
                self.overlay.append(self.manager._highlight_geometry(pv.PolyData(np.asarray(positions)), color, size=13))

    def _mark_path(self, args):
        if MODEL_BODY_PATH in args:
            wire = native_pattern_wire(args[MODEL_BODY_PATH], args['reverse'], self.prefix.results,
                                              {self.source_id: self.names})[0]
        else:
            wire = open_path(args['path'], self.prefix.results, args['reverse'],
                             closed_circle=args.get(CLOSED_BODY_PATH, False))
        self.path_wire = wire
        distance = self.inputs['distance']
        self.path_length.setText(f'{wire.length / distance.length_scale:.8g}{distance.suffix()}')
        points = np.asarray([tuple(wire.position_at(t)) for t in np.linspace(0., 1., 97)])
        self.path_actor = self.manager._highlight_geometry(pv.lines_from_points(points), '#e6ab54', width=3)
        self.overlay.append(self.path_actor)
        fraction = self.number_value(args[BODY_PATTERN_OPTIONS].get('path_start_percent', 0.)) / 100.
        if 0. <= fraction <= 1.:
            anchor = wire.length * fraction
            arrow = pv.Arrow(start=tuple(wire.position_at(anchor, cad.PositionMode.LENGTH)),
                             direction=tuple(wire.tangent_at(anchor, cad.PositionMode.LENGTH)),
                             scale=wire.length * .09)
            self.start_actor = self.manager._highlight_geometry(arrow, '#e6ab54')
            self.overlay.append(self.start_actor)

    def update_preview(self, *_):
        if self.closed:
            return
        self.timer.stop()
        self._erase_overlay()
        self.active_feature = self.result_shape = None
        self.ok.setEnabled(False)
        indices = self.selected_indices()
        self._sync_fields(indices)
        self._mark_model_path_edges()
        layout_available = False
        try:
            kind, args = self.parameters(indices)
            if self.layout_kind == 'path':
                self._mark_path(args)
            slots, _ = body_pattern_slots(kind, args, self.source, self.source_id, self.names,
                                           self.prefix.results, self.number_value, self.count_value, editing_slots=True)
            layout_available = True
            self._show_slots(slots)
            active_disabled = self.suppressed & {key for key, _ in slots}
            options = args[BODY_PATTERN_OPTIONS]
            if active_disabled:
                options['suppressed_slots'] = sorted(active_disabled)
            if not indices:
                raise ValueError('Choose one or more bodies to pattern.')
            self._show_markers(slots, self.bodies[indices[0]])
            generated = replace(self.feature, kind=kind, parameters=args)
            if generated != self.render_key:
                self.render_result, _ = build_body_pattern(generated, self.source, self.names, self.prefix.results,
                                                           self.number_value, self.count_value)
                self.render_key, self.render_mesh = generated, None
            self._handle_frames(args, indices)
            if self.preview.isChecked():
                if self.render_mesh is None:
                    copies = self.render_result.solids()[len(self.bodies):]
                    self.render_mesh = b123d_to_pro_mesh(cad.Part(copies), .025, .16)
                self.preview_actor = self.manager.plotter.add_mesh(self.render_mesh, name='native_body_pattern_preview',
                    color='#54b6ca', opacity=.62, pickable=False, reset_camera=False, render=False)
            self.active_feature, self.result_shape = generated, self.render_result
            active = len(slots) - len(active_disabled)
            self.message.setText(self.translate('{count} enabled instances · {bodies} new bodies').format(
                count=active, bodies=active * len(indices)))
            self.ok.setEnabled(self.pick_role not in (*self.axis_buttons, 'path_start', 'model_path'))
        except (ValueError, KeyError, RuntimeError) as exc:
            if not layout_available:
                self._show_slots(())
            self.message.setText(self.translate(str(exc)))
        if self.handle is not None:
            self.handle.sync(render=False)
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()

    def flush_preview(self):
        if not self.timer.isActive():
            return False
        self.update_preview()
        return True

    def accept(self):
        if self.timer.isActive():
            self.update_preview()
        if not self.ok.isEnabled() or self.active_feature is None:
            return
        try:
            if self.manager.parametric_graph is not self.graph:
                raise ValueError('The model changed. Reopen Body Pattern.')
            feature = self.active_feature
            if self.editing:
                self.candidate = self.graph if feature == self.editing else self.graph.replacing(feature)
            else:
                self.candidate = self.graph.inserting(len(self.graph.features), [feature])
            if feature.id not in self.candidate.results:
                raise ValueError(self.candidate.blocked.get(feature.id, 'Body Pattern failed to rebuild.'))
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return
        super().accept()

    def cleanup(self, *_):
        self.closed = True
        self.timer.stop()
        if self.handle is not None:
            self.handle.close()
            self.handle = None
        self._erase_overlay()
        if self.history is not None:
            self.history.close()
            self.history = None
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()
