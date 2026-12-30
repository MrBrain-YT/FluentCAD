"""Parameter form and live preview for timeline features with stored settings."""
from copy import deepcopy
from dataclasses import replace

from PySide6 import QtCore, QtWidgets
import build123d as cad

from UI.main.corner_transition_controls import CornerTransitionControls
from UI.main.timeline_preview import TimelinePreview
from UI.model.document_units import LENGTH_UNITS, length_expression
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import FeatureGraph
from UI.model.hole_clearance import CLEARANCE_DIAMETERS, CLEARANCE_FITS, clearance_diameter
from UI.model.hole_operation import HOLE_BODY_SCOPE
from UI.model.tapped_hole import TAP_SPAN
from UI.model.thread_classes import CLASS_PROFILE
from UI.model.taper_pipe_threads import NPT_THREADS, taper_pipe_thread
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.trihedral_corner import CORNER_SPAN
from UI.model.surface_operations import DEFAULT_HOLE_TIP_ANGLE, HOLE_DRILL_POINTS, hole_drill_point_available


_CHOICES = {
    'operation': ('new_body', 'join', 'cut', 'intersect'),
    'path_distribution': ('full_path', 'extent', 'spacing'),
    'plane': ('XY', 'XZ', 'YZ'), 'axis': ('X', 'Y', 'Z'),
    'hole_kind': ('simple', 'counterbore', 'countersink'),
    'drill_point': tuple(value for _, value in HOLE_DRILL_POINTS),
    'tolerance': ('6H', '6G', '6g', '6h'),
}
_VECTOR_LABELS = {
    'position': ('X', 'Y', 'Z'), 'translation': ('X', 'Y', 'Z'),
    'rotation': ('X', 'Y', 'Z'), 'pivot': ('X', 'Y', 'Z'), 'center': ('X', 'Y', 'Z'),
    'origin': ('X', 'Y', 'Z'), 'normal': ('X', 'Y', 'Z'), 'factors': ('X', 'Y', 'Z'),
}
_DIMENSIONS = {'box': ('Width', 'Depth', 'Height'), 'cylinder': ('Radius', 'Height'), 'sphere': ('Radius',),
               'cone': ('Bottom radius', 'Top radius', 'Height'), 'torus': ('Major radius', 'Tube radius')}
_LENGTH_KEYS = {'hole_end_clearance', 'distance', 'offset', 'thickness', 'outside', 'radius', 'end_radius', 'chord_length', 'first_setback', 'second_setback', 'diameter', 'depth',
                'head_depth', 'head_diameter', 'taper_length', TAP_SPAN, 'second_distance', 'offset_u', 'offset_v', 'spacing_x', 'spacing_y', 'extent_x', 'extent_y', 'dimensions',
                'position', 'translation', 'pivot', 'center', 'origin', 'diameter_offset'}


def _label(name):
    return name.replace('_', ' ').capitalize()


class FeatureEditor(QtWidgets.QDialog):
    def __init__(self, owner, feature):
        super().__init__(owner.window)
        self.owner = owner
        self.manager = owner.action_manager
        self.feature = feature
        self.graph = self.manager.parametric_graph
        self.prefix = self.graph.before(feature.id)
        self.edited = None
        self.result_shape = None
        self.preview = None
        self.fields = {}
        self.hole_cut_fields = {}
        self.setWindowTitle(f'Edit {feature.name}')
        self.setAccessibleName(f'Timeline editor for {feature.name}')
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        layout.addLayout(form)
        self.custom_tap_span = None
        self.unified_class_reference = None
        self.corner_transition = None
        if ((feature.kind == 'chamfer' and 'edge_groups' in feature.parameters)
                or (feature.kind == 'fillet' and {'edges','edge_groups'} & feature.parameters.keys())):
            self.corner_transition = CornerTransitionControls(self, form, bevel=feature.kind == 'chamfer',
                    saved=feature.parameters, variables=self.prefix.values_for(), unit=self.manager.document_units)
            self.corner_transition.changed.connect(self.schedule)
            # Keep the existing public Timeline field key for the style.
            self.fields[('corner_type',)] = self.corner_transition.mode, feature.parameters.get('corner_type', 'default')
        if feature.kind == 'hole' and feature.parameters.get('designation'):
            from UI.main.unified_hole_class_controls import (
                UNIFIED_SERIES_LABEL, ThreadProfileSelector, refresh_hole_class,
            )
            from UI.model.thread_library import THREAD_LIBRARIES

            saved = feature.parameters
            standard = saved.get('tap_standard', 'iso_metric')
            form.addRow('Thread Standard', QtWidgets.QLabel(
                UNIFIED_SERIES_LABEL if standard == 'unified_inch' else 'ISO Metric'))
            self.add_field(form, ('designation',), 'Thread', saved['designation'],
                           choices=tuple(THREAD_LIBRARIES[standard]), literal=True)
            self.thread_class_profile = ThreadProfileSelector(form, self.schedule, saved)
            field = QtWidgets.QComboBox()
            field.setObjectName('timelineHoleUnifiedClass' if standard == 'unified_inch' else 'timelineHoleMetricClass')
            self.fields[('tolerance',)] = field, saved.get('tolerance')
            form.addRow('Thread class', field)
            self.unified_class_reference = QtWidgets.QLabel()
            self.unified_class_reference.setWordWrap(True)
            form.addRow(self.unified_class_reference)
            refresh_hole_class(field, standard, saved['designation'], saved.get(CLASS_PROFILE),
                               self.unified_class_reference, selected=saved.get('tolerance'))
            field.currentIndexChanged.connect(self.schedule)
            if not saved.get('through_all') and saved.get('depth_target') is None:
                self.custom_tap_span = QtWidgets.QCheckBox('Limit cylindrical thread length')
                self.custom_tap_span.setChecked(TAP_SPAN in saved)
                form.addRow(self.custom_tap_span)
                self.custom_tap_span.toggled.connect(self.schedule)
                span = saved.get(TAP_SPAN, {'start': 0., 'length': 3.})
                self.add_field(form, (TAP_SPAN, 'start'), 'Thread Start Offset', span['start'])
                self.add_field(form, (TAP_SPAN, 'length'), 'Thread Length', span['length'])
        for key, value in feature.parameters.items():
            if self.corner_transition is not None and key in ('corner_type', CORNER_SPAN):
                continue
            if key in ('type', 'base_id', 'reviewed_edges', 'full_round_cap') or (
                    feature.kind == 'hole' and key in ('circular_reference_branch', 'round_hole_limit', 'drill_point', 'tip_angle', 'designation', 'tolerance', 'tap_standard', CLASS_PROFILE, TAP_SPAN, 'modeled_taper')):
                continue
            if feature.kind == 'hole' and key == 'diameter' and (
                    feature.parameters.get('clearance') or feature.parameters.get('taper_tap') or feature.parameters.get('designation')):
                continue
            if feature.kind == 'datum_point' and feature.parameters.get('method') in (
                    'point_edge_plane', 'point_center', 'point_three_planes', 'point_two_edges') and key == 'method':
                continue
            if feature.kind == 'datum_axis' and feature.parameters.get('method') in (
                    'axis_two_planes', 'axis_normal_through_point', 'axis_surface_two_planes',
                    'axis_surface_normal_through_point', 'axis_surface_center', 'axis_surface_curved_normal') and key == 'method':
                continue
            if feature.kind == 'datum_plane' and feature.parameters.get('method') in ('tangent', 'two_edges', 'perpendicular_plane', 'sketch_plane_on_surface') and key == 'method':
                continue
            if feature.kind == 'hole' and key == 'clearance':
                form.addRow('Standard', QtWidgets.QLabel('ISO 273'))
                self.add_field(form, ('clearance', 'size'), 'Fastener Size', value['size'],
                               choices=tuple(CLEARANCE_DIAMETERS), literal=True)
                self.add_field(form, ('clearance', 'fit'), 'Fit', value['fit'], choices=CLEARANCE_FITS)
                self.clearance_value = QtWidgets.QLabel()
                form.addRow('Diameter', self.clearance_value)
            elif feature.kind == 'hole' and key == 'taper_tap':
                self.taper_standard=QtWidgets.QLabel('NPT · Cosmetic')
                form.addRow('Standard',self.taper_standard)
                self.add_field(form, ('taper_tap', 'size'), 'NPT Size', value['size'],
                               choices=tuple(NPT_THREADS), literal=True)
                self.taper_value = QtWidgets.QLabel()
                form.addRow('Entry diameter / default length', self.taper_value)
                self.add_field(form,('modeled_taper',),'Modeled taper thread',feature.parameters.get('modeled_taper',False))
                if 'left' not in feature.parameters:
                    self.add_field(form, ('left',), 'Left hand thread', False)
            elif feature.kind == 'hole' and key == HOLE_BODY_SCOPE:
                self.add_hole_cut_fields(form, value)
            elif feature.kind == 'hole' and key == 'position_references':
                for index, record in enumerate(value):
                    self.add_field(form, ('position_references', index, 'distance'),
                                   f'Reference {index + 1} Radial Distance' if record.get('circular_boundary')
                                   else f'Reference {index + 1} Distance', record['distance'])
            elif (feature.kind == 'hole' and key in ('offset_u', 'offset_v')
                  and (len(feature.parameters.get('position_references') or ()) == 2
                       or feature.parameters.get('hole_rims'))):
                continue
            elif feature.kind == 'fillet' and key == 'edge_groups':
                self.add_fillet_groups(form, value)
            elif feature.kind == 'fillet' and key == 'curvature_fillet':
                for setting, title in (('first_setback', 'Setback'), ('tangency_weight', 'Tangency Weight')):
                    self.add_field(form, (key, setting), title, value[setting])
            elif feature.kind == 'fillet' and key == 'asymmetric_fillet':
                for setting, title in (('first_setback', 'Setback 1'), ('second_setback', 'Setback 2'),
                                       ('flip', 'Flip Sides')):
                    self.add_field(form, (key, setting), title, value[setting])
            elif feature.kind == 'fillet' and key == 'rule_fillet':
                from UI.model.rule_fillet import RULE_EDGE_TYPES

                path = ('rule_fillet', 'edge_type')
                self.add_field(form, path, 'Edge Type', value.get('edge_type', 'both'),
                               choices=tuple(key for _, key in RULE_EDGE_TYPES))
                field = self.fields[path][0]
                for title, key in RULE_EDGE_TYPES:
                    field.setItemText(field.findData(key), title)
            elif feature.kind == 'chamfer' and key == 'edge_groups':
                self.add_chamfer_groups(form, value)
            elif feature.kind == 'chamfer' and key == 'corner_type':
                continue
            elif key in _VECTOR_LABELS and isinstance(value, (tuple, list)):
                for index, field in enumerate(value):
                    axes = _VECTOR_LABELS[key]
                    self.add_field(form, (key, index), f'{_label(key)} {axes[index] if index < len(axes) else index + 1}', field)
            elif key == 'dimensions' and isinstance(value, (tuple, list)):
                titles = _DIMENSIONS.get(feature.parameters.get('type'), ())
                for index, field in enumerate(value):
                    self.add_field(form, (key, index), titles[index] if index < len(titles) else f'Dimension {index + 1}', field)
            elif isinstance(value, (bool, float, int, str)):
                self.add_field(form, (key,), _label(key), value)
                if feature.kind == 'hole' and key == 'depth':
                    form.labelForField(self.fields[('depth',)][0]).setToolTip(
                        'Depth for an angled drill point measures to the full-diameter shoulder.')
                    self.add_field(form, ('drill_point',), 'Drill Point', feature.parameters.get('drill_point', 'flat'))
                    self.add_field(form, ('tip_angle',), 'Tip Angle (°)', feature.parameters.get('tip_angle', DEFAULT_HOLE_TIP_ANGLE))
            elif value:
                hint = QtWidgets.QLabel('Saved scene selection')
                hint.setProperty('role', 'muted')
                form.addRow(_label(key), hint)
        if not self.fields:
            label = QtWidgets.QLabel('This operation uses selections saved on the timeline.')
            label.setWordWrap(True)
            layout.addWidget(label)
        from UI.main.reference_repair_dialog import reference_slots
        if any(reference_slots(feature.parameters)):
            reselect = QtWidgets.QPushButton('Reselect Geometry…')
            reselect.clicked.connect(self.reselect)
            layout.addWidget(reselect)
        self.message = QtWidgets.QLabel()
        self.message.setProperty('role', 'error')
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self.refresh)
        self.history = TimelinePreview(self.manager, graph=self.prefix)
        self.history.show_solid(feature.input_id if feature.input_id in self.prefix.results
                                and hasattr(self.prefix.results[feature.input_id], 'solids') else self.prefix.latest_solid_id)
        self.finished.connect(self.cleanup)
        self.form = form
        self.update_drill_point_rows()
        self.refresh()

    def add_hole_cut_fields(self, form, selection):
        names = self.prefix.body_names.get(self.feature.input_id, ())
        cut_widget = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(cut_widget)
        grid.setContentsMargins(0, 0, 0, 0)
        for index, name in enumerate(names):
            if not name or names.count(name) != 1:
                continue
            field = QtWidgets.QCheckBox(f'Body {index + 1}')
            field.setChecked(name in selection)
            field.toggled.connect(self.schedule)
            self.hole_cut_fields[name] = field
            grid.addWidget(field, index // 2, index % 2)
        form.addRow('Objects to Cut', cut_widget)

    def add_fillet_groups(self, form, groups):
        for index, group in enumerate(groups):
            count = len(group['edges'])
            title = QtWidgets.QLabel(f'Selection Set {index + 1} · {count} ' + ('edge' if count == 1 else 'edges'))
            title.setProperty('role', 'muted')
            form.addRow(title)
            variable = group.get('end_radius') is not None
            size_key = 'chord_length' if 'chord_length' in group else 'radius'
            label = 'Chord Length' if size_key == 'chord_length' else 'Start Radius' if variable else 'Radius'
            self.add_field(form, ('edge_groups', index, size_key), f'Set {index + 1} {label}', group[size_key])
            if variable:
                self.add_field(form, ('edge_groups', index, 'end_radius'),
                               f'Set {index + 1} End Radius', group['end_radius'])
            for point_index, point in enumerate(group.get('radius_points', ())):
                path = ('edge_groups', index, 'radius_points', point_index)
                title = f'Point {point_index + 1}'
                self.add_field(form, (*path, 'position_percent'), f'{title} Position (%)', point['position_percent'])
                self.add_field(form, (*path, 'radius'), f'{title} Radius', point['radius'])

    def add_chamfer_groups(self, form, groups):
        from UI.model.chamfer_operations import CHAMFER_TYPES

        labels = {mode: label for label, mode in CHAMFER_TYPES}
        for index, group in enumerate(groups):
            title = QtWidgets.QLabel(f'Selection Set {index + 1} · {labels[group["mode"]]}')
            title.setProperty('role', 'muted')
            form.addRow(title)
            base = ('edge_groups', index)
            self.add_field(form, (*base, 'distance'), f'Set {index + 1} Distance', group['distance'])
            for key, label in (('second_distance', 'Distance 2'), ('angle', 'Angle (°)'), ('flip', 'Flip')):
                if key in group:
                    self.add_field(form, (*base, key), f'Set {index + 1} {label}', group[key])

    def add_field(self, form, path, title, value, *, choices=None, literal=False):
        options = choices if choices is not None else _CHOICES.get(path[-1])
        if isinstance(value, bool):
            field = QtWidgets.QCheckBox()
            field.setChecked(value)
            field.toggled.connect(self.schedule)
        elif options is not None and value in options:
            field = QtWidgets.QComboBox()
            for option in options:
                field.addItem(option if literal else _label(option), option)
            field.setCurrentIndex(field.findData(value))
            field.currentIndexChanged.connect(self.schedule)
        else:
            display = str(value)
            length = path[0] in _LENGTH_KEYS or path[-1] in _LENGTH_KEYS
            unit = self.manager.document_units if length else 'mm'
            if unit != 'mm' and isinstance(value, (int, float)):
                display = f'{value / LENGTH_UNITS[unit]:.12g}'
            if length:
                title += f' ({unit})'
            field = QtWidgets.QLineEdit(display)
            field.setProperty('originalText', display)
            field.setProperty('lengthUnit', unit)
            field.setAccessibleName(title)
            field.textChanged.connect(self.schedule)
        self.fields[path] = field, value
        form.addRow(title, field)

    def drill_point_state(self):
        if ('drill_point',) not in self.fields:
            return False, False
        through = self.fields.get(('through_all',))
        threaded = self.fields.get(('designation',))
        params = self.feature.parameters
        if params.get('taper_tap'):
            return False, False
        available = hole_drill_point_available(
            through_all=through[0].isChecked() if through is not None else params.get('through_all', False),
            target=params.get('depth_target'),
            designation=threaded[0].currentData() if threaded is not None else params.get('designation'),
        )
        return available, available and self.fields[('drill_point',)][0].currentData() == 'angle'

    def update_drill_point_rows(self):
        if self.unified_class_reference is not None:
            from UI.main.unified_hole_class_controls import refresh_hole_class

            designation = self.fields[('designation',)][0].currentData()
            translate = getattr(getattr(self.owner, 'shell_language', None), 'text', str)
            standard = self.feature.parameters.get('tap_standard', 'iso_metric')
            modeled = self.fields.get(('modeled',))
            field = self.fields[('tolerance',)][0]
            recipe = self.thread_class_profile.refresh(standard, modeled is None or modeled[0].isChecked(),
                                                       field.currentData(), designation=designation)
            refresh_hole_class(field, standard, designation, recipe, self.unified_class_reference, translate)
            self.form.setRowVisible(self.unified_class_reference, bool(self.unified_class_reference.text()))
        if self.custom_tap_span is not None:
            checked = self.custom_tap_span.isChecked()
            through = self.fields.get(('through_all',))
            allowed = through is None or not through[0].isChecked()
            self.form.setRowVisible(self.custom_tap_span, allowed)
            for name in ('start', 'length'):
                self.form.setRowVisible(self.fields[(TAP_SPAN, name)][0], checked and allowed)
        visible, angled = self.drill_point_state()
        if ('drill_point',) in self.fields:
            self.form.setRowVisible(self.fields[('drill_point',)][0], visible)
            self.form.setRowVisible(self.fields[('tip_angle',)][0], angled)
        if ('clearance', 'size') in self.fields:
            selection = {'standard': 'iso273', **{
                key: self.fields[('clearance', key)][0].currentData() for key in ('size', 'fit')
            }}
            unit = self.manager.document_units
            self.clearance_value.setText(f'{clearance_diameter(selection) / LENGTH_UNITS[unit]:.5g} {unit}')
        if ('taper_tap', 'size') in self.fields:
            tap = taper_pipe_thread({'standard': 'npt', 'size': self.fields[('taper_tap', 'size')][0].currentData()})
            unit = self.manager.document_units
            factor = LENGTH_UNITS[unit]
            self.taper_value.setText(f'{2 * tap.minor_radius() / factor:.5g} / {tap.default_length / factor:.5g} {unit}')
            self.taper_standard.setText('NPT · Modeled nominal' if self.fields[('modeled_taper',)][0].isChecked() else 'NPT · Cosmetic')

    def parameters(self):
        variables = self.prefix.values_for()
        parameters = deepcopy(self.feature.parameters)
        if self.feature.kind == 'hole' and HOLE_BODY_SCOPE in parameters:
            parameters[HOLE_BODY_SCOPE] = [name for name, field in self.hole_cut_fields.items() if field.isChecked()]
        _, angled = self.drill_point_state()
        if self.feature.kind == 'hole' and not angled:
            parameters.pop('drill_point', None)
            parameters.pop('tip_angle', None)
        span_active = (self.custom_tap_span is not None and not self.custom_tap_span.isHidden()
                       and self.custom_tap_span.isChecked())
        if self.corner_transition is not None:
            parameters.pop('corner_type', None)
            parameters.pop(CORNER_SPAN, None)
            parameters.update(self.corner_transition.parameters())
        if span_active:
            parameters.setdefault(TAP_SPAN, {})
        else:
            parameters.pop(TAP_SPAN, None)
        for path, (field, original) in self.fields.items():
            if self.corner_transition is not None and path == ('corner_type',):
                continue
            if path[0] == TAP_SPAN and not span_active:
                continue
            if path in (('drill_point',), ('tip_angle',)) and not angled:
                continue
            if isinstance(field, QtWidgets.QCheckBox):
                value = field.isChecked()
            elif isinstance(field, QtWidgets.QComboBox):
                value = field.currentData()
            else:
                value = field.text().strip()
                if value == field.property('originalText'):
                    value = original
                elif path[-1] == 'position_percent':
                    try:
                        value = float(value)
                    except ValueError as exc:
                        raise ValueError('Enter a numeric radius-point position between 0 and 100.') from exc
                elif isinstance(original, (int, float)) or path[-1] == 'tip_angle':
                    value = length_expression(value, field.property('lengthUnit'))
                    evaluate_expression(value, variables)
                elif not value:
                    raise ValueError(f'Enter a value for {_label(path[0])}.')
                elif path[0] in _LENGTH_KEYS or path[-1] in _LENGTH_KEYS:
                    value = length_expression(value, field.property('lengthUnit'))
            target = parameters
            for key, next_key in zip(path, path[1:]):
                if isinstance(target[key], tuple) and isinstance(next_key, int):
                    target[key] = list(target[key])
                target = target[key]
            if (path, value) in ((('rule_fillet', 'edge_type'), 'both'), (('corner_type',), 'default'),
                                 (('finite_hole_end',), False), (('modeled_taper',), False)):
                target.pop(path[-1], None)
            else:
                target[path[-1]] = value
        if self.unified_class_reference is not None:
            parameters.pop(CLASS_PROFILE, None)
            if parameters.get('tolerance') and self.thread_class_profile.currentData():
                parameters[CLASS_PROFILE] = self.thread_class_profile.currentData()
                parameters.setdefault('modeled', True)
            if parameters.get('tolerance') is None and 'tolerance' not in self.feature.parameters:
                parameters.pop('tolerance', None)
        return parameters

    def schedule(self):
        self.update_drill_point_rows()
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        self.timer.start()

    def refresh(self):
        self.edited = self.result_shape = None
        if self.preview is not None:
            self.manager.plotter.remove_actor(self.preview, render=False)
            self.preview = None
        if self.history.actor is not None:
            self.history.actor.SetVisibility(True)
        try:
            edited = replace(self.feature, parameters=self.parameters())
            preview = FeatureGraph([*self.prefix.features, edited], self.graph.parameters, previous=self.prefix)
            if edited.id not in preview.results:
                raise ValueError(preview.blocked.get(edited.id, 'This feature has no result.'))
            shape = preview.results[edited.id]
            geometry = shape
            if isinstance(shape, cad.Plane):
                geometry = cad.Face.make_rect(8., 8., shape)
            if isinstance(geometry, cad.Shape) and geometry.wrapped is not None:
                self.preview = self.manager.plotter.add_mesh(b123d_to_pro_mesh(geometry), color='#51b4de',
                                                             opacity=.72, pickable=False, reset_camera=False, render=False)
                if self.history.actor is not None:
                    self.history.actor.SetVisibility(False)
            self.edited = edited
            self.result_shape = shape if shape is not None else edited
            self.message.clear()
        except (ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(self.edited is not None)
        self.manager.plotter.render()

    def accept(self):
        if self.timer.isActive():
            self.timer.stop()
            self.refresh()
        if self.edited is not None:
            super().accept()

    def reselect(self):
        self.reselecting_geometry = True
        self.reject()
        QtCore.QTimer.singleShot(0, lambda: self.owner.open_reference_repair(self.feature))

    def cleanup(self):
        self.timer.stop()
        if self.preview is not None:
            self.manager.plotter.remove_actor(self.preview, render=False)
        self.history.close()
