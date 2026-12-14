"""Pattern real construction planes, axes, and points without requiring a solid."""

from dataclasses import replace

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.operation_fields import compact_form
from UI.model.body_pattern import BODY_PATTERN_OPTIONS
from UI.model.construction_pattern import (
    CHILD, DATUM_TYPES, KIND, candidate_graph, plan, transform_datum,
)
from UI.model.construction_display import ExtentFrame
from UI.model.expressions import evaluate_expression
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.path_pattern import eligible_sketch_paths


class ConstructionPatternDialog(QtWidgets.QDialog):
    kind = KIND

    def __init__(self, manager, parent=None, *, editing=None, selection=(), translate=None):
        super().__init__(parent)
        self.manager, self.editing = manager, editing
        self.translate = translate or (lambda text: text)
        self.graph = manager.parametric_graph
        self.result_shape = self.candidate = None
        self.current = None
        self.overlays = []
        self.closed = False
        self.pick_edge_for = None
        if self.graph is None:
            raise ValueError('Create a construction plane, axis or point first.')
        self.prefix = self.graph.before(editing.id) if editing else self.graph
        self.step = len(self.prefix.features)
        self.features = {item.id: item for item in self.prefix.features}
        self.kinds = {identity: item.kind for identity, item in self.features.items()}
        self.values = self.prefix.values_for()
        self.suffix = self.graph.features[self.step + 1:] if editing else ()
        self.dependents = ({item.id: feature_dependencies(item) for item in self.suffix
                            if item.id in self.graph.results} if editing else {})
        self.feature = editing or Feature.create('Construction Pattern', KIND, {})
        saved = self.feature.parameters
        initial_layout = saved.get('layout', 'rectangular_pattern')
        settings = saved.get('layout_args', {})
        options = settings.get(BODY_PATTERN_OPTIONS, {})
        self.disabled = set(options.get('suppressed_slots', ()))
        self.last_family = self._layout_family(initial_layout)
        self.setWindowTitle(self.translate('Construction Pattern'))
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(70)
        self.timer.timeout.connect(self.refresh)
        self.form = compact_form()
        box = QtWidgets.QVBoxLayout(self)
        box.addLayout(self.form)

        self.solid_id = self.prefix.latest_solid_id
        self.solid = self.prefix.latest_solid
        self.can_pick_edges = self.solid is not None and self.solid is self.graph.latest_solid
        self.edge_buttons = {}
        self.seed_rows = {}

        self.seeds = QtWidgets.QListWidget()
        self.seeds.setMaximumHeight(110)
        self.seeds.setAccessibleName(self.translate('Construction objects'))
        chosen = set(saved.get('seeds', selection))
        for item in self.features.values():
            if item.kind not in DATUM_TYPES or not isinstance(self.prefix.results.get(item.id), DATUM_TYPES[item.kind]):
                continue
            row = QtWidgets.QListWidgetItem(item.name, self.seeds)
            self.seed_rows[item.id] = row
            row.setData(QtCore.Qt.UserRole, item.id)
            row.setToolTip(self.translate({'datum_plane': 'Plane', 'datum_axis': 'Axis',
                                           'datum_point': 'Point'}[item.kind]))
            row.setCheckState(QtCore.Qt.Checked if item.id in chosen else QtCore.Qt.Unchecked)
        if not self.seeds.count():
            raise ValueError('Create an available construction plane, axis or point first.')
        if self.seeds.count() == 1 and not chosen:
            self.seeds.item(0).setCheckState(QtCore.Qt.Checked)
        self.form.addRow(self.translate('Construction objects'), self.seeds)
        self.seeds.itemChanged.connect(self.queue_refresh)
        self.layout_mode = self.combo(
            self.form, 'Layout', (('Rectangular pattern', 'rectangular_pattern'),
                                  ('Circular pattern', 'circular_pattern'), ('Pattern on Path', 'path_pattern')),
            self.last_family)

        axis_choices = [(name, name) for name in 'XYZ']
        axis_choices.extend((item.name, {'kind': 'datum_axis', 'feature_id': item.id})
                            for item in self.features.values() if item.kind == 'datum_axis'
                            and isinstance(self.prefix.results.get(item.id), cad.Axis))
        self.pages = QtWidgets.QStackedWidget()
        self.form.addRow(self.pages)
        self.stacks = {}
        for layout in ('rectangular_pattern', 'circular_pattern', 'path_pattern'):
            widget = QtWidgets.QWidget()
            self.stacks[layout] = compact_form()
            widget.setLayout(self.stacks[layout])
            self.pages.addWidget(widget)

        rect = self.stacks['rectangular_pattern']
        self.rect_fields = {}
        for tag in 'xy':
            key = tag.upper()
            use_extent = 'extent_' + tag in settings
            direction = self.direction(rect, f'Direction {key}', axis_choices,
                                       settings.get('direction_' + tag, key), tag)
            count = self.count(rect, f'Count {key}', settings.get('count_' + tag, 3 if tag == 'x' else 1))
            measure = self.combo(rect, f'Distance type {key}', (('Spacing', 'spacing'), ('Extent', 'extent')),
                                 'extent' if use_extent else 'spacing')
            distance = self.number(rect, f'Distance {key}', settings.get(('extent_' if use_extent else 'spacing_') + tag, 10.))
            symmetric = self.check(rect, f'Symmetric {key}', settings.get('symmetric_' + tag, False))
            self.rect_fields[tag] = direction, count, measure, distance, symmetric

        circular = self.stacks['circular_pattern']
        self.axis = self.direction(circular, 'Axis', axis_choices,
                                   settings.get('axis_selection', settings.get('axis', 'Z')), 'c')
        self.center = [self.number(circular, 'Center ' + axis.upper(), value)
                       for axis, value in zip('xyz', settings.get('center', (0., 0., 0.)), strict=True)]

        self.circular_count = self.count(circular, 'Total count', settings.get('count', 4), minimum=2)
        self.circular_mode = self.combo(circular, 'Distribution', (('Full', 'full'), ('Partial', 'partial'),
                                         ('Symmetric', 'symmetric')), options.get('circular_distribution', 'full'))
        self.angle = self.number(circular, 'Angle', settings.get('angle', 180.), unit='angle')
        self.reverse_full = self.check(circular, 'Reverse direction', settings.get('angle') == -360.)

        path = self.stacks['path_pattern']
        self.paths = tuple(eligible_sketch_paths(tuple(self.features.values()), self.prefix.results))
        self.path = self.combo(path, 'Sketch path', [('Choose a sketch path', None),
                               *((name, refs) for name, refs, _wire in self.paths)], settings.get('path'))
        self.path_count = self.count(path, 'Total count', settings.get('count', 3), minimum=2)
        self.path_mode = self.combo(path, 'Distribution', (('Full path', 'full_path'), ('Spacing', 'spacing'),
                                    ('Extent', 'extent')), settings.get('path_distribution', 'full_path'))
        self.distance = self.number(path, 'Distance', settings.get('distance', 10.) or 10.)
        self.start = self.number(path, 'Start Point', options.get('path_start_percent', 0.), unit='percent')
        self.reverse_path = self.check(path, 'Reverse path', settings.get('reverse', False))
        self.symmetric_path = self.check(path, 'Symmetric', options.get('symmetric_path', False))
        self.follow = self.check(path, 'Path Direction', initial_layout == 'path_direction_pattern')
        self.follow.setToolTip(self.translate('Follow the tangent of one straight sketch segment or circular arc.'))

        self.slots = QtWidgets.QListWidget()
        self.slots.setMaximumHeight(100)
        self.slots.setAccessibleName(self.translate('Pattern instances'))
        self.slots.itemChanged.connect(self.change_slot)
        self.form.addRow(self.translate('Pattern instances'), self.slots)
        self.preview = self.check(self.form, 'Preview', True)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.form.addRow(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        box.addWidget(self.buttons)
        self.finished.connect(self.cleanup)
        self.refresh()

    @staticmethod
    def _layout_family(layout):
        return 'path_pattern' if layout == 'path_direction_pattern' else layout

    def combo(self, form, label, options, value):
        field = QtWidgets.QComboBox()
        for title, key in options:
            field.addItem(self.translate(title), key)
        field.setCurrentIndex(next((i for i in range(field.count()) if field.itemData(i) == value), -1))
        field.currentIndexChanged.connect(self.queue_refresh)
        form.addRow(self.translate(label), field)
        return field

    def direction(self, form, label, axes, current, role):
        is_edge = isinstance(current, dict) and current.get('kind') in ('edge', 'circular_edge')
        options = [*axes, *((('Selected edge', current),) if is_edge else ())]
        field = self.combo(form, label, options, current)
        if self.can_pick_edges:
            button = QtWidgets.QPushButton(self.translate('Pick edge'))
            button.setCheckable(True)
            button.clicked.connect(lambda enabled: self.pick_direction(role if enabled else None))
            self.edge_buttons[role] = button
            form.addRow(button)
        return field

    def pick_direction(self, role):
        self.pick_edge_for = role
        for key, button in self.edge_buttons.items():
            button.setChecked(key == role)
        if role is not None:
            hint = 'Click closer to a straight or circular edge.' if role == 'c' else 'Click closer to a straight edge.'
            self.message.setText(self.translate(hint))

    def cancel_geometry_pick(self):
        if self.pick_edge_for is None:
            return False
        self.pick_direction(None)
        self.queue_refresh()
        return True

    def scene_click(self):
        role = self.pick_edge_for
        if role is None:
            actors = {actor: identity for identity in self.seed_rows
                      if (actor := self.manager.plotter.actors.get(self.manager.datum_actor_name(identity))) is not None}
            picker = self.manager._pick_actor(actors, tolerance=.007)
            identity = actors.get(picker.GetActor()) if picker is not None else None
            if identity is not None:
                row = self.seed_rows[identity]
                row.setCheckState(QtCore.Qt.Unchecked if row.checkState() == QtCore.Qt.Checked else QtCore.Qt.Checked)
            return
        actor = self.manager.plotter.actors.get('main_part')
        if not self.can_pick_edges or actor is None:
            return
        face_index, _ = self.manager._get_face_under_mouse(actor)
        faces = self.solid.faces()
        if not 0 <= face_index < len(faces):
            return
        edges = self.solid.edges()
        allowed = (cad.GeomType.LINE, cad.GeomType.CIRCLE) if role == 'c' else (cad.GeomType.LINE,)
        local = faces[face_index].edges()
        candidates = [i for i, edge in enumerate(edges)
                      if edge.geom_type in allowed and any(edge.is_same(entry) for entry in local)]
        index = self.manager._nearest_edge(edges, candidates)
        if index is None:
            return
        try:
            reference = make_reference(self.solid_id, self.solid, 'edge', index,
                                       self.prefix.body_names.get(self.solid_id), body_frame=True)
        except ValueError as exc:
            self.message.setText(self.translate(str(exc)))
            return
        choice = {'kind': 'circular_edge' if edges[index].geom_type == cad.GeomType.CIRCLE else 'edge',
                  'reference': reference}
        field = self.axis if role == 'c' else self.rect_fields[role][0]
        old = next((i for i in range(field.count()) if isinstance(data := field.itemData(i), dict)
                    and data.get('kind') in ('edge', 'circular_edge')), None)
        if old is None:
            field.addItem(self.translate('Selected edge'), choice)
            field.setCurrentIndex(field.count() - 1)
        else:
            field.setItemData(old, choice)
            field.setCurrentIndex(old)
        self.pick_direction(None)
        self.queue_refresh()

    def check(self, form, label, value):
        field = QtWidgets.QCheckBox(self.translate(label))
        field.setChecked(value)
        field.toggled.connect(self.queue_refresh)
        form.addRow(field)
        return field

    def count(self, form, label, value, minimum=1):
        field = QtWidgets.QSpinBox()
        field.setRange(minimum, 97)
        field.setValue(value)
        field.valueChanged.connect(self.queue_refresh)
        form.addRow(self.translate(label), field)
        return field

    def number(self, form, label, value, *, unit='length'):
        field = ExpressionSpinBox()
        field.setDecimals(8)
        if unit == 'length':
            field.setRange(-1.e8, 1.e8)
            field.set_length_unit(self.manager.document_units)
        elif unit == 'angle':
            field.setRange(-360., 360.)
            field.setSuffix('°')
        else:
            field.setRange(0., 100.)
            field.setSuffix('%')
        field.load_parameter(value, self.values)
        field.valueChanged.connect(self.queue_refresh)
        field.editingFinished.connect(self.queue_refresh)
        form.addRow(self.translate(label), field)
        return field

    @staticmethod
    def value(field):
        return field.stored_expression() or field.value()

    def queue_refresh(self, *_):
        if not self.closed:
            self.ok.setEnabled(False)
            self.timer.start()

    def change_slot(self, item):
        key = item.data(QtCore.Qt.UserRole)
        if item.checkState() == QtCore.Qt.Checked:
            self.disabled.discard(key)
        else:
            self.disabled.add(key)
        self.queue_refresh()

    def parameters(self):
        layout = family = self.layout_mode.currentData()
        if family != self.last_family:
            self.disabled.clear()
            self.pick_direction(None)
            self.last_family = family
        self.pages.setCurrentIndex(self.layout_mode.currentIndex())
        opts = {'suppressed_slots': sorted(self.disabled)}
        settings = {BODY_PATTERN_OPTIONS: opts}
        if layout == 'rectangular_pattern':
            for key, (direction, count, measure, distance, symmetric) in self.rect_fields.items():
                choice = direction.currentData()
                if choice is None:
                    raise ValueError('Choose an available pattern direction.')
                settings['direction_' + key] = choice
                settings['count_' + key] = count.value()
                settings[measure.currentData() + '_' + key] = self.value(distance)
                settings['symmetric_' + key] = symmetric.isChecked()
        elif layout == 'circular_pattern':
            mode = self.circular_mode.currentData()
            self.angle.setEnabled(mode != 'full')
            self.reverse_full.setEnabled(mode == 'full')
            choice = self.axis.currentData()
            for center in self.center:
                center.setEnabled(isinstance(choice, str))
            if isinstance(choice, str):
                settings['axis'] = choice
                settings['center'] = [self.value(field) for field in self.center]
            elif isinstance(choice, dict):
                settings['axis_selection'] = choice
            else:
                raise ValueError('Choose an available axis.')
            opts['circular_distribution'] = mode
            settings.update(count=self.circular_count.value(),
                            angle=(-360. if self.reverse_full.isChecked() else 360.) if mode == 'full'
                            else self.value(self.angle))
        else:
            if self.follow.isChecked():
                layout = 'path_direction_pattern'
            self.distance.setEnabled(self.path_mode.currentData() != 'full_path')
            settings.update(path=self.path.currentData(), count=self.path_count.value(),
                            path_distribution=self.path_mode.currentData(), distance=self.value(self.distance),
                            reverse=self.reverse_path.isChecked())
            opts.update(path_start_percent=self.value(self.start), symmetric_path=self.symmetric_path.isChecked())
        seeds = [self.seeds.item(i).data(QtCore.Qt.UserRole) for i in range(self.seeds.count())
                 if self.seeds.item(i).checkState() == QtCore.Qt.Checked]
        owners = {choice.get('reference', {}).get('feature_id')
                  for choice in (settings.get('direction_x'), settings.get('direction_y'), settings.get('axis_selection'))
                  if isinstance(choice, dict) and choice.get('kind') in ('edge', 'circular_edge')}
        if len(owners) > 1:
            raise ValueError('Pattern directions must use edges from the same timeline state.')
        return dict(layout=layout, seeds=seeds, layout_owner=next(iter(owners), None), layout_args=settings)

    def clear_overlays(self):
        for name in self.overlays:
            self.manager.plotter.remove_actor(name, render=False)
        self.overlays.clear()

    def draw(self, planned):
        for slot, location in planned.positions.items():
            if slot in planned.suppressed:
                continue
            for seed, datum in planned.datums.items():
                copy = transform_datum(datum, location)
                if isinstance(copy, cad.Vector):
                    mesh = pv.PolyData(np.asarray([tuple(copy)]))
                    styles = dict(point_size=9., render_points_as_spheres=True)
                else:
                    points = ExtentFrame.from_datum(copy).standard()
                    mesh = (pv.PolyData(points, faces=[4, 0, 1, 2, 3]) if isinstance(copy, cad.Plane)
                            else pv.PolyData(points, lines=[2, 0, 1]))
                    styles = (dict(opacity=.24, show_edges=True) if isinstance(copy, cad.Plane)
                              else dict(line_width=2.))
                name = f'construction_preview_{self.feature.id}_{slot}_{seed}'
                self.overlays.append(name)
                self.manager.plotter.add_mesh(mesh, name=name, color='#55d8c6', pickable=False,
                                              reset_camera=False, render=False, **styles)

    def blocked_dependents(self, planned):
        if not self.suffix:
            return 0
        unavailable = set()
        impacted = 0
        for item in self.suffix:
            args = item.parameters
            if (item.input_id == self.feature.id and args.get('method') == CHILD
                    and item.id in self.graph.results):
                slot = args['slot']
                if (args['family'] != planned.family or args['seed'] not in planned.datums
                        or slot not in planned.positions or slot in planned.suppressed):
                    unavailable.add(item.id)
            elif self.dependents.get(item.id, set()).intersection(unavailable):
                unavailable.add(item.id)
                impacted += 1
        return impacted

    def refresh(self):
        self.timer.stop()
        self.current = None
        self.ok.setEnabled(False)
        self.clear_overlays()
        try:
            args = self.parameters()
            # Counts are fixed integers. Other fields may use document expressions.
            planned = plan(args, self.kinds, self.prefix.results, self.prefix.body_names,
                           lambda value: evaluate_expression(str(value), self.values), int, editing_slots=True)
            self.disabled.intersection_update(planned.positions)
            args['layout_args'][BODY_PATTERN_OPTIONS]['suppressed_slots'] = sorted(self.disabled)
            with QtCore.QSignalBlocker(self.slots):
                current = [self.slots.item(i).data(QtCore.Qt.UserRole) for i in range(self.slots.count())]
                if current != list(planned.positions):
                    self.slots.clear()
                    for key in planned.positions:
                        item = QtWidgets.QListWidgetItem(key, self.slots)
                        item.setData(QtCore.Qt.UserRole, key)
                        item.setCheckState(QtCore.Qt.Unchecked if key in self.disabled else QtCore.Qt.Checked)
            if self.preview.isChecked():
                self.draw(planned)
            self.current = replace(self.feature, parameters=args)
            impacted = self.blocked_dependents(planned)
            if impacted:
                self.message.setText(self.translate('Downstream steps blocked by unavailable copies: {count}.')
                                     .format(count=impacted))
            else:
                self.message.clear()
            self.ok.setEnabled(True)
        except (ValueError, KeyError, TypeError, RuntimeError) as exc:
            with QtCore.QSignalBlocker(self.slots):
                self.slots.clear()
            self.clear_overlays()
            self.message.setText(self.translate(str(exc)))
        self.manager.plotter.render()

    def accept(self):
        self.refresh()
        if self.current is None:
            return
        try:
            if self.manager.parametric_graph is not self.graph:
                raise ValueError('The model changed. Reopen Construction Pattern.')
            self.candidate = (self.graph if self.editing == self.current
                              else candidate_graph(self.graph, self.step, self.current))
            self.result_shape = self.candidate.results[self.feature.id]
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return
        super().accept()

    def visible_new_instances(self):
        prior = {item.id for item in self.graph.features}
        return [item.id for item in self.candidate.features if item.input_id == self.feature.id
                and item.parameters.get('method') == CHILD and item.id not in prior
                and item.id in self.candidate.results]

    def cleanup(self, *_):
        self.closed = True
        self.timer.stop()
        self.clear_overlays()
        self.manager.plotter.render()
