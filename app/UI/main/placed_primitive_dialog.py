"""Under-ViewCube creation and Timeline editing of associative primitives."""

from copy import deepcopy
from dataclasses import dataclass

import build123d as cad
import pyvista as pv
from OCP.Standard import Standard_Failure
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.panel_inputs import run_viewport_tool
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature, FeatureGraph, resolve_parameters
from UI.model.geometry_references import resolve_reference
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.placed_primitive import (
    DIMENSION_NAMES, OPERATIONS, PLACED_PRIMITIVE_KIND, PLANE_NAMES, PRIMITIVE_NAMES,
    capture_face_support, plan_placed_primitive, resolve_primitive_frame,
)


class CompactPlacementNumber(ExpressionSpinBox):
    def textFromValue(self, value):
        text = super().textFromValue(value)
        point = self.locale().decimalPoint()
        if point in text and text.replace(point, '', 1).lstrip('+-').isdecimal():
            return text.rstrip('0').rstrip(point)
        return text


@dataclass(frozen=True, slots=True)
class SupportChoice:
    key: tuple
    label: str
    recipe: dict | None = None


def _choice_index(control, key):
    # Qt compares QVariant values in findData, not Python equality on tuple
    # payloads (particularly when editing a pre-existing body-local choice).
    return next((index for index in range(control.count()) if control.itemData(index) == key), -1)


def primitive_choices(prefix, hidden, translate, *, editing=None):
    """Cheap choice catalog. Only the selected face gets a persistent reference."""
    choices = [SupportChoice(('origin', plane), translate('Origin {plane}').format(plane=plane),
                             {'mode': 'origin', 'plane': plane}) for plane in PLANE_NAMES]
    for step in prefix.features:
        if isinstance(prefix.results.get(step.id), cad.Plane):
            choices.append(SupportChoice(('datum', step.id), step.name, {'mode': 'datum', 'feature_id': step.id}))
    solid_id = prefix.latest_solid_id
    stock = prefix.latest_solid
    saved_supports = (() if editing is None else tuple(
        recipe for field in ('support', 'extent_support')
        if (recipe := editing.parameters.get(field)) and recipe['mode'] == 'face'))
    face_histories = [solid_id] if solid_id else []
    for recipe in saved_supports:
        if recipe['face']['feature_id'] not in face_histories:
            face_histories.insert(0, recipe['face']['feature_id'])
    stock_names = tuple(prefix.body_names.get(solid_id, ()))
    titles = {name: translate('Body {number}').format(number=index + 1) for index, name in enumerate(stock_names)}
    for identity in face_histories:
        current = prefix.results.get(identity)
        if current is None or not hasattr(current, 'faces'):
            continue
        names = tuple(prefix.body_names.get(identity, ()))
        # Map the faces once. The picker must not perform pairwise topology
        # queries between every face in every body in a large project.
        owner_map = {}
        for body, key in zip(current.solids(), names):
            if key in hidden:
                continue
            for face in body.faces():
                if face.geom_type != cad.GeomType.PLANE:
                    continue
                hashed = hash(face.wrapped)
                owner_map.setdefault(hashed, []).append((face, key))
        existing = {}
        for recipe in saved_supports:
            if recipe['face']['feature_id'] == identity:
                try:
                    index = resolve_reference(recipe['face'], current, identity, tolerance=1.e-6, body_names=names)
                    existing[index] = recipe
                except ValueError:
                    pass
        source = prefix.feature_step(identity)
        included = 0
        for index, face in enumerate(current.faces()):
            if face.geom_type != cad.GeomType.PLANE:
                continue
            matching = {key for member, key in owner_map.get(hash(face.wrapped), ()) if member.is_same(face)}
            if len(matching) != 1 and index not in existing:
                continue
            if included >= 256 and index not in existing:
                continue
            included += 1

            previous = existing.get(index)
            key = next(iter(matching), previous['face']['body_id'] if previous is not None else '')
            x, y, z = face.center()
            name = translate('{body}: Face {number} ({x:.4g}, {y:.4g}, {z:.4g})').format(
                body=titles.get(key, source.name if source is not None else translate('Body')),
                number=index + 1, x=x, y=y, z=z)
            choices.append(SupportChoice(('face', identity, index), name, previous))
    return choices, tuple((name, titles[name]) for name in stock_names if name not in hidden)


class PlacedPrimitiveDialog(QtWidgets.QDialog):
    def __init__(self, owner, graph, *, editing=None, default_kind='box', hidden=(), current=lambda: True, active_face=None):
        super().__init__(owner.window)
        self.owner, self.graph, self.editing, self.is_current = owner, graph, editing, current
        self.manager = owner.action_manager
        self.unit = self.manager.document_units
        self.tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        self.setObjectName('placedPrimitiveDialog')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(self.tr('Edit Placed Primitive' if editing is not None else 'Placed Primitive'))
        self.prefix = graph.before(editing.id) if editing is not None else graph
        self.hidden = frozenset(hidden)
        self.choices, self.bodies = primitive_choices(self.prefix, self.hidden, self.tr, editing=editing)
        self.option_by_key = {choice.key: choice for choice in self.choices}
        self.original = editing.parameters if editing is not None else None
        self.feature = editing or Feature.create(PRIMITIVE_NAMES[default_kind], PLACED_PRIMITIVE_KIND, {})
        self.proposal, self._plan_key = None, None
        self.preview_actors = []
        self.pick_actor = self.pick_mesh = self.pick_role = None
        self.practice_faces = ()
        self.stock_baseline = None
        self._token = self.feature.id[:8]
        self.variables = resolve_parameters(self.prefix.parameters, quantities=True)
        for feature in self.prefix.features:
            self.variables.update(self.prefix.measurements.get(feature.id, {}))
        self.variables.update(self.prefix.model_dimensions_for())
        layout = QtWidgets.QVBoxLayout(self)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setObjectName('placedPrimitiveTabs')
        layout.addWidget(self.tabs)
        self.schedule = QtCore.QTimer(self)
        self.schedule.setSingleShot(True)
        self.schedule.setInterval(135)
        self.schedule.timeout.connect(self.refresh)

        self._shape_forms()
        self._placement_forms()
        self._boolean_forms()

        self.readout = QtWidgets.QLabel()
        self.readout.setTextFormat(QtCore.Qt.PlainText)
        self.readout.setWordWrap(True)
        self.readout.setObjectName('placedPrimitiveSummary')
        layout.addWidget(self.readout)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setText(self.tr('Cancel'))
        self.confirm = buttons.addButton(self.tr('Apply Placement'), QtWidgets.QDialogButtonBox.AcceptRole)
        self.confirm.setEnabled(False)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.finished.connect(self.close_overlays)
        if self.original is not None:
            self.load(self.original)
        else:
            self.kind.setCurrentIndex(self.kind.findData(default_kind))
            if type(active_face) is int:
                hit = _choice_index(self.support, ('face', self.prefix.latest_solid_id, active_face))
                if hit >= 0:
                    self.support.setCurrentIndex(hit)
        self._shape_changed()
        self._operation_changed()

    def _page(self, title):
        tab = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(tab)
        form.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.AllNonFixedFieldsGrow)
        self.tabs.addTab(tab, self.tr(title))
        return form

    def _number(self, default, *, angle=False, name):
        field = CompactPlacementNumber()
        field.setObjectName(name)
        field.setRange(-1.e6, 1.e6)
        field.setDecimals(8)
        field.setKeyboardTracking(False)
        if angle:
            field.setSuffix('°')
        else:
            field.set_length_unit(self.unit)
        field.setValue(default)
        field.variables = self.variables
        field.valueChanged.connect(self.queue_preview)
        field.lineEdit().textEdited.connect(self.queue_preview)
        return field

    def _shape_forms(self):
        form = self.shape_form = self._page('Shape')
        self.kind = QtWidgets.QComboBox()
        self.kind.setObjectName('placedPrimitiveKind')
        for key, label in PRIMITIVE_NAMES.items():
            self.kind.addItem(self.tr(label), key)
        if self.editing is not None:
            self.kind.setEnabled(False)
        defaults = {'box': (20., 14., 10.), 'cylinder': (7., 12.), 'cone': (8., 4., 12.),
                    'sphere': (8.,), 'torus': (18., 5.)}
        form.addRow(self.tr('Primitive'), self.kind)
        self.dimension_fields = {}
        for kind, labels in DIMENSION_NAMES.items():
            widgets = []
            for n, (label, default) in enumerate(zip(labels, defaults[kind], strict=True)):
                field = self._number(default, name=f'placedPrimitiveDimension_{kind}_{n}')
                form.addRow(self.tr(label), field)
                widgets.append(field)
            self.dimension_fields[kind] = tuple(widgets)

        self.sweep = self._number(360., angle=True, name='placedPrimitiveSweep')
        self.start_angle = self._number(0., angle=True, name='placedPrimitiveStart')
        form.addRow(self.tr('Sweep angle'), self.sweep)
        form.addRow(self.tr('Start angle'), self.start_angle)
        self.bands = {}
        for kind, names, values in (('sphere', ('Lower latitude', 'Upper latitude'), (-90., 90.)),
                                      ('torus', ('Tube start angle', 'Tube end angle'), (0., 360.))):
            pair = []
            for index, (name, value) in enumerate(zip(names, values, strict=True)):
                field = self._number(value, angle=True, name=f'placedPrimitiveBand_{kind}_{index}')
                form.addRow(self.tr(name), field)
                pair.append(field)
            self.bands[kind] = tuple(pair)
        self.extent = QtWidgets.QCheckBox(self.tr('Height up to plane'))
        self.extent.setObjectName('placedPrimitiveHeightMode')
        form.addRow(self.extent)
        self.terminal = QtWidgets.QComboBox()
        self.terminal.setObjectName('placedPrimitiveHeightPlane')
        self.terminal.addItem(self.tr('Choose a height limit…'), None)
        for value in self.choices:
            self.terminal.addItem(value.label, value.key)
        form.addRow(self.tr('Height limit'), self.terminal)
        self.clearance = self._number(0., name='placedPrimitiveEndClearance')
        form.addRow(self.tr('End clearance'), self.clearance)
        self.extent.toggled.connect(self._shape_changed)
        self.terminal.currentIndexChanged.connect(self.queue_preview)
        self.kind.currentIndexChanged.connect(self._shape_changed)

    def _placement_forms(self):
        form = self._page('Placement')
        self.support = QtWidgets.QComboBox()
        self.support.setObjectName('placedPrimitiveSupport')
        self.support.setMinimumContentsLength(14)
        self.support.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        for value in self.choices:
            self.support.addItem(value.label, value.key)
        label = QtWidgets.QLabel(self.tr('Placement support'))
        label.setBuddy(self.support)
        self.support.setAccessibleName(label.text())
        form.addRow(label)
        form.addRow(self.support)
        self.pick_support_button = QtWidgets.QPushButton(self.tr('Pick placement face in 3D'))
        self.pick_support_button.setObjectName('placedPrimitivePickSupport')
        self.pick_support_button.clicked.connect(lambda: self.toggle_pick('support'))
        self.pick_support_button.setEnabled(bool(self.bodies))
        form.addRow(self.pick_support_button)
        self.pick_point = QtWidgets.QCheckBox(self.tr('Place U and V at the picked point'))
        self.pick_point.setChecked(True)
        form.addRow(self.pick_point)
        self.position = tuple(self._number(0., name=f'placedPrimitiveOffset{axis}') for axis in 'UVW')
        for axis, field in zip('UVW', self.position, strict=True):
            form.addRow(self.tr('Local {axis}').format(axis=axis), field)
        self.roll = self._number(0., angle=True, name='placedPrimitiveRoll')
        form.addRow(self.tr('Frame roll'), self.roll)
        self.flip = QtWidgets.QCheckBox(self.tr('Flip normal'))
        self.seat = QtWidgets.QCheckBox(self.tr('Seat on support'))
        self.seat.setChecked(True)
        self.seat.setToolTip(self.tr('The lowest point along the local normal touches the offset support plane.'))
        form.addRow(self.flip)
        form.addRow(self.seat)
        self.axes = QtWidgets.QCheckBox(self.tr('Show local axes'))
        self.axes.setChecked(True)
        form.addRow(self.axes)
        self.support.currentIndexChanged.connect(self.queue_preview)
        self.flip.toggled.connect(self.queue_preview)
        self.seat.toggled.connect(self.queue_preview)
        self.axes.toggled.connect(self.queue_preview)

    def _boolean_forms(self):
        self.operation_form = form = self._page('Operation')
        self.operation = QtWidgets.QComboBox()
        self.operation.setObjectName('placedPrimitiveOperation')
        self.target = QtWidgets.QComboBox()
        self.target.setObjectName('placedPrimitiveTarget')
        self.target.addItem(self.tr('Select a target body…'), None)
        for key, title in self.bodies:
            self.target.addItem(title, key)
        for key, text in zip(OPERATIONS, ('New body', 'Join', 'Cut', 'Intersect'), strict=True):
            if self.bodies or key == 'new_body':
                self.operation.addItem(self.tr(text), key)
        form.addRow(self.tr('Operation'), self.operation)
        form.addRow(self.tr('Target body'), self.target)
        self.pick_target_button = QtWidgets.QPushButton(self.tr('Pick target body in 3D'))
        self.pick_target_button.setObjectName('placedPrimitivePickTarget')
        self.pick_target_button.clicked.connect(lambda: self.toggle_pick('target'))
        form.addRow(self.pick_target_button)
        tip = QtWidgets.QLabel(self.tr('Join, Cut and Intersect affect only the named target body.'))
        tip.setWordWrap(True)
        form.addRow(tip)
        self.operation.currentIndexChanged.connect(self._operation_changed)
        self.target.currentIndexChanged.connect(self.queue_preview)

    def _set_support_control(self, control, support):
        if support['mode'] == 'origin':
            key = ('origin', support['plane'])
        elif support['mode'] == 'datum':
            key = ('datum', support['feature_id'])
        else:
            saved = next((choice for choice in self.choices if choice.recipe == support), None)
            key = saved.key if saved is not None else None
        index = _choice_index(control, key) if key is not None else -1
        if index < 0:
            control.insertItem(0, self.tr('Original support unavailable'), None)
            control.setCurrentIndex(0)
        else:
            control.setCurrentIndex(index)

    def load(self, args):
        kind = args['type']
        self.kind.setCurrentIndex(self.kind.findData(kind))
        self._set_support_control(self.support, args['support'])
        saved_extent = args.get('extent_support')
        if saved_extent is not None:
            self._set_support_control(self.terminal, saved_extent)
            self.extent.setChecked(True)
            self.clearance.load_parameter(args.get('end_clearance', 0.), self.variables)
        for field, value in zip(self.dimension_fields[kind], args['dimensions'], strict=True):
            field.load_parameter(value, self.variables)
        for field, value in zip(self.position, args['position'], strict=True):
            field.load_parameter(value, self.variables)
        self.roll.load_parameter(args['roll'], self.variables)
        self.flip.setChecked(args['flip'])
        self.seat.setChecked(args['seat'])
        self.sweep.load_parameter(args.get('sweep', 360.), self.variables)
        self.start_angle.load_parameter(args.get('start_angle', 0.), self.variables)
        if kind in self.bands:
            bounds = (-90., 90.) if kind == 'sphere' else (0., 360.)
            for field, key, default in zip(self.bands[kind], ('lower_angle', 'upper_angle'), bounds, strict=True):
                field.load_parameter(args.get(key, default), self.variables)
        operation = args['operation']
        if self.operation.findData(operation) < 0:
            self.operation.addItem(self.tr('Original target unavailable'), operation)
        self.operation.setCurrentIndex(self.operation.findData(operation))
        self.target.setCurrentIndex(max(0, self.target.findData(args.get('target_body'))))

    def _shape_changed(self, *_):
        kind = self.kind.currentData()
        for group, fields in (*self.dimension_fields.items(), *self.bands.items()):
            for field in fields:
                self.shape_form.setRowVisible(field, group == kind)
        for field in (self.sweep, self.start_angle):
            self.shape_form.setRowVisible(field, kind != 'box')
        can_limit = kind in ('box', 'cylinder', 'cone')
        use_limit = can_limit and self.extent.isChecked()
        self.shape_form.setRowVisible(self.extent, can_limit)
        for field in (self.terminal, self.clearance):
            self.shape_form.setRowVisible(field, use_limit)
        if use_limit:
            self.shape_form.setRowVisible(self.dimension_fields[kind][-1], False)
        if hasattr(self, 'seat'):
            self.seat.setEnabled(not use_limit)
            if use_limit:
                self.seat.setChecked(True)
        self.queue_preview()

    def _operation_changed(self, *_):
        use_target = self.operation.currentData() != 'new_body'
        self.operation_form.setRowVisible(self.target, use_target)
        self.operation_form.setRowVisible(self.pick_target_button, use_target and bool(self.bodies))
        if not use_target and self.pick_role == 'target':
            self.cancel_pick()
        self.queue_preview()

    def queue_preview(self, *_):
        if self.pick_role is not None:
            return
        if hasattr(self, 'confirm'):
            self.confirm.setEnabled(False)
        self.schedule.start()

    @staticmethod
    def _value(field):
        # Take the authored text before focus leaves the field. A pending
        # expression must never publish the prior numeric preview.
        line = field.lineEdit().text()
        text = field._expression(line)
        if not field.hasAcceptableInput():
            raise ValueError('Enter valid numeric expressions before applying placement.')
        expression = field.stored_expression()
        from UI.model.expressions import model_expression

        if expression and field._expression(line) == expression:
            return expression
        return text if model_expression(text) else field._evaluate(text)

    def _chosen_support(self, control):
        choice = self.option_by_key.get(control.currentData())
        if choice is None:
            raise ValueError('Choose a valid placement support.')
        if choice.recipe is not None:
            return choice.recipe
        _, identity, index = choice.key
        return capture_face_support(identity, self.prefix.results[identity], index,
                                    self.prefix.body_names.get(identity, ()))

    def arguments(self):
        kind = self.kind.currentData()
        use_limit = kind in ('box', 'cylinder', 'cone') and self.extent.isChecked()
        fields = self.dimension_fields[kind]
        dims = [self._value(field) for field in (fields[:-1] if use_limit else fields)]
        if use_limit:
            dims.append(max(1., fields[-1].value()))
        args = {'type': kind, 'dimensions': dims, 'support': self._chosen_support(self.support),
                'position': [self._value(field) for field in self.position],
                'seat': self.seat.isChecked(), 'flip': self.flip.isChecked(), 'roll': self._value(self.roll),
                'operation': self.operation.currentData()}
        if kind != 'box':
            args.update(sweep=self._value(self.sweep), start_angle=self._value(self.start_angle))
        if kind in self.bands:
            low, high = self.bands[kind]
            args.update(lower_angle=self._value(low), upper_angle=self._value(high))
        if args['operation'] != 'new_body':
            args['target_body'] = self.target.currentData()
        if use_limit:
            args.update(extent_support=self._chosen_support(self.terminal), end_clearance=self._value(self.clearance))
        return args

    def toggle_pick(self, role):
        if self.pick_role == role:
            self.cancel_pick()
            self.refresh()
            return
        self.cancel_pick()
        if not self.is_current() or not self.bodies or self.prefix.latest_solid is None:
            return
        stock = self.prefix.latest_solid
        names = self.prefix.body_names.get(self.prefix.latest_solid_id, ())
        visible = [body for body, name in zip(stock.solids(), names, strict=True) if name not in self.hidden]
        if not visible:
            return
        preview = cad.Part(visible)
        source_faces = stock.faces()
        by_hash = {}
        for index, original in enumerate(source_faces):
            by_hash.setdefault(hash(original.wrapped), []).append((index, original))
        face_indices = []
        for face in preview.faces():
            possible = tuple(index for index, original in by_hash.get(hash(face.wrapped), ()) if original.is_same(face))
            face_indices.append(possible[0] if len(possible) == 1 else None)
        try:
            self.pick_mesh = b123d_to_pro_mesh(preview, tol=.025, ang=.18)
            self.pick_actor = self._actor(self.pick_mesh, '#80abc4', .65)
            self.manager.plotter.add_actor(self.pick_actor, pickable=True, render=False, reset_camera=False,
                                           name=f'placed-primitive-{self._token}-pick', remove_existing_actor=False)
        except (ValueError, RuntimeError, Standard_Failure) as exc:
            self.cancel_pick()
            self.readout.setText(self.tr(str(exc)))
            return
        self.schedule.stop()
        self.clear_preview(render=False)
        stock_actor = self.manager.plotter.actors.get('main_part')
        if stock_actor is not None:
            self.stock_baseline = stock_actor, stock_actor.GetVisibility()
            stock_actor.SetVisibility(False)
        self.practice_faces = tuple(face_indices)
        self.pick_role = role
        self.confirm.setEnabled(False)
        self.pick_support_button.setText(self.tr('Cancel picking' if role == 'support' else 'Pick placement face in 3D'))
        self.pick_target_button.setText(self.tr('Cancel picking' if role == 'target' else 'Pick target body in 3D'))
        self.readout.setText(self.tr('Click a planar face on the displayed stock.' if role == 'support'
                                     else 'Click the one body to use as the Boolean target.'))
        self.manager.plotter.render()

    def cancel_pick(self):
        if self.pick_actor is not None:
            self.manager.plotter.remove_actor(self.pick_actor, render=False, reset_camera=False)
        if self.stock_baseline is not None:
            actor, visible = self.stock_baseline
            if self.manager.plotter.actors.get('main_part') is actor:
                actor.SetVisibility(visible)
        self.pick_actor = self.pick_mesh = self.pick_role = self.stock_baseline = None
        self.practice_faces = ()
        if hasattr(self, 'pick_support_button'):
            self.pick_support_button.setText(self.tr('Pick placement face in 3D'))
        if hasattr(self, 'pick_target_button'):
            self.pick_target_button.setText(self.tr('Pick target body in 3D'))

    def close_overlays(self, *_):
        self.schedule.stop()
        was_picking = self.pick_role is not None
        self.cancel_pick()
        self.clear_preview()
        if was_picking:
            self.manager.plotter.render()

    def scene_click(self):
        if self.pick_role is None or not self.is_current():
            return
        hit = self.manager._pick_actor((self.pick_actor,), tolerance=.004)
        if hit is None or hit.GetActor() != self.pick_actor:
            return
        cell = hit.GetCellId()
        if not 0 <= cell < self.pick_mesh.n_cells:
            return
        index = self.practice_faces[int(self.pick_mesh.cell_data['face_id'][cell])]
        if index is not None:
            self.select_picked_face(index, hit.GetPickPosition())

    def select_picked_face(self, face_index, world_point=None):
        """Select the exact picked face/body. Fields and graph are unchanged on an invalid hit."""
        if self.pick_role is None or not self.is_current():
            return False
        stock, identity = self.prefix.latest_solid, self.prefix.latest_solid_id
        if not 0 <= face_index < len(faces := stock.faces()):
            return False
        face = faces[face_index]
        names = tuple(self.prefix.body_names.get(identity, ()))
        try:
            if self.pick_role == 'support':
                recipe = capture_face_support(identity, stock, face_index, names)
                if recipe['face']['body_id'] in self.hidden:
                    raise ValueError('Choose a visible planar face for placement.')
                position = None
                if self.pick_point.isChecked() and world_point is not None:
                    frame = resolve_primitive_frame(recipe, self.prefix.results, self.prefix.body_names)
                    point = cad.Vector(world_point)
                    if face.distance_to(cad.Vertex(*point)) > 2.e-4:
                        raise ValueError('The picked point was not on the exact planar face.')
                    local = frame.to_local_coords(point)
                    position = local.X, local.Y * (-1. if self.flip.isChecked() else 1.)
                key = ('face', identity, face_index)
                if key not in self.option_by_key:
                    choice = SupportChoice(key, self.tr('Picked face {number}').format(number=face_index + 1), recipe)
                    self.option_by_key[key] = choice
                    self.support.addItem(choice.label, choice.key)
                    self.terminal.addItem(choice.label, choice.key)
                self.cancel_pick()
                self.support.setCurrentIndex(_choice_index(self.support, key))
                if position is not None:
                    for field, value in zip(self.position[:2], position, strict=True):
                        field.load_parameter(value, self.variables)
            else:
                owners = [name for body, name in zip(stock.solids(), names, strict=True)
                          if name not in self.hidden and any(member.is_same(face) for member in body.faces())]
                if len(owners) != 1 or self.target.findData(owners[0]) < 0:
                    raise ValueError('Choose one visible body to use as the target.')
                self.cancel_pick()
                self.target.setCurrentIndex(self.target.findData(owners[0]))
        except (ValueError, RuntimeError, Standard_Failure) as exc:
            self.readout.setText(self.tr(str(exc)))
            return False
        self.refresh()
        return True

    def clear_preview(self, *_args, render=True):
        for actor in self.preview_actors:
            self.manager.plotter.remove_actor(actor, reset_camera=False, render=False)
        dirty = bool(self.preview_actors)
        self.preview_actors.clear()
        if render and dirty:
            self.manager.plotter.render()

    @staticmethod
    def _actor(mesh, color, opacity, *, width=1., lighting=True):
        mapper = pv.DataSetMapper(dataset=mesh)
        mapper.ScalarVisibilityOff()
        actor = pv.Actor(mapper=mapper)
        actor.prop.color = color
        actor.prop.opacity = opacity
        actor.prop.line_width = width
        actor.prop.lighting = lighting
        actor.SetUseBounds(False)
        return actor

    def _attach_preview(self, mesh, color, opacity, name, **style):
        actor = self._actor(mesh, color, opacity, **style)
        self.preview_actors.append(actor)
        # Keep the handle before add_actor: a rendering hook may raise after
        # attachment, and rollback still has to remove the exact prop.
        self.manager.plotter.add_actor(actor, pickable=False, render=False, reset_camera=False,
                                       name=f'placed-primitive-{self._token}-{name}', remove_existing_actor=False)

    def _display(self, witness):
        tool = witness.tool
        # The preview has its own actors and deep CAD copies. Deflection
        # changes made by preview tessellation do not mutate model bodies.
        def add_shape(shape, shade, opacity, name):
            mesh = b123d_to_pro_mesh(deepcopy(shape), tol=.025, ang=.18)
            self._attach_preview(mesh, shade, opacity, name)

        if witness.changed_body is not None:
            add_shape(tool, '#ffc06a', .30, 'tool')
            add_shape(witness.changed_shape, '#54d6c0', .80, 'result')
        else:
            add_shape(tool, '#54d6c0', .85, 'tool')
        if self.axes.isChecked():
            box = tool.bounding_box()
            size = .36 * max(box.size.X, box.size.Y, box.size.Z)
            base = witness.frame.origin
            for label, direction, color in (('U', witness.frame.x_dir, '#fb847a'),
                                            ('V', witness.frame.y_dir, '#94ed94'),
                                            ('W', witness.frame.z_dir, '#83c6ff')):
                segment = pv.Line(tuple(base), tuple(base + direction * size))
                self._attach_preview(segment, color, 1., f'axis-{label}', width=4., lighting=False)
        self.manager.plotter.render()

    def refresh(self):
        self.schedule.stop()
        self.confirm.setEnabled(False)
        if self.pick_role is not None:
            return False
        try:
            if not self.is_current():
                raise ValueError('The document or model changed. Reopen Placed Primitive.')
            args = self.arguments()
            key = (args, self.axes.isChecked())
            if self.proposal is None or key != self._plan_key:
                self.clear_preview(render=False)
                original = self.original
                stamp = self.feature
                # Localize the menu and controls, not the existing model naming convention.
                if original is None and stamp.name != PRIMITIVE_NAMES[args['type']]:
                    from dataclasses import replace

                    stamp = replace(stamp, name=PRIMITIVE_NAMES[args['type']])
                self.proposal = plan_placed_primitive(self.graph, stamp, args, editing=self.editing is not None)
                self._display(self.proposal.witness)
                self._plan_key = key
            result = self.proposal.witness
            factor = LENGTH_UNITS[self.unit]**3
            if result.changed_body is None:
                message = self.tr('New solid volume: {volume:.6g} {unit}³.').format(
                    volume=result.tool.volume/factor, unit=self.unit)
            else:
                message = self.tr('Selected body after operation: {volume:.6g} {unit}³. Other bodies stay unchanged.').format(
                    volume=result.changed_shape.volume/factor, unit=self.unit)
            self.readout.setText(message)
            self.confirm.setEnabled(True)
        except (ValueError, RuntimeError, Standard_Failure) as exc:
            self.proposal = self._plan_key = None
            self.clear_preview()
            self.readout.setText(self.tr(str(exc)))
        return self.proposal is not None

    def accept(self):
        if self.refresh() and self.is_current():
            super().accept()


def open_placed_primitive(owner, *, editing=None, default_kind='box', initial=None):
    manager = owner.action_manager
    if not owner._direct_model_allowed():
        return False
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    saved, part = manager.parametric_graph, manager.current_part
    if manager.active_component_occurrence is not None:
        owner.report_status(tr('Activate Root before placing a primitive.'))
        return False
    if saved is None and part is not None:
        owner.report_status(tr('Convert the snapshot to parametric mode before placing a primitive.'))
        return False
    if editing is not None and (saved is None or saved.feature_step(editing.id) != editing
                                or editing.id not in saved.results):
        owner.report_status(tr('Choose an active placed primitive to edit.'))
        return False
    tabs = getattr(owner, 'documents', None)
    document = getattr(tabs, 'current', None)
    revision = saved.to_data() if saved is not None else None

    def current():
        return (manager is owner.action_manager and manager.parametric_graph is saved
                and manager.current_part is part and getattr(tabs, 'current', None) is document
                and getattr(owner, 'documents', None) is tabs and manager.active_component_occurrence is None
                and (saved is None or saved.to_data() == revision))

    if not current():
        return False
    graph = saved if saved is not None else FeatureGraph()
    hidden = owner.hidden_extrude_body_ids() or ()
    field = manager.selected_face_id if editing is None else None
    dialog = None
    try:
        dialog = PlacedPrimitiveDialog(owner, graph, editing=editing, default_kind=default_kind, hidden=hidden,
                                       current=current, active_face=field)
        if initial is not None and editing is None:
            dimensions, position = initial
            for field, value in zip(dialog.dimension_fields[default_kind], dimensions, strict=True):
                field.load_parameter(value, dialog.variables)
            for field, value in zip(dialog.position, position, strict=True):
                field.load_parameter(value, dialog.variables)
            dialog.support.setCurrentIndex(0)
            dialog.seat.setChecked(False)
        holding, old_pick = manager.interaction_locked, manager.operation_scene_click
        manager.interaction_locked = True
        manager.operation_scene_click = dialog.scene_click
        try:
            dialog.refresh()
            owner.report_status(tr('Review the placement before applying.'))
            if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
                return False
        finally:
            manager.interaction_locked = holding
            manager.operation_scene_click = old_pick
        if not current() or not owner._direct_model_allowed() or dialog.proposal is None:
            raise ValueError('The document or model changed. Reopen Placed Primitive.')
        candidate = dialog.proposal.candidate
        manager.install_parametric_graph(candidate, preserve_camera=part is not None,
                                         initial_undo=graph if saved is None else None)
    except (ValueError, RuntimeError, Standard_Failure) as exc:
        owner.report_status(tr(str(exc)))
        return False
    finally:
        if dialog is not None:
            dialog.close_overlays()
            dialog.deleteLater()
    owner.report_status(tr('Placed primitive updated.' if editing is not None else 'Placed primitive added.'))
    return True
