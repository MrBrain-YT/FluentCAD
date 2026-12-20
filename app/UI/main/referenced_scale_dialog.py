"""Reviewed Scale with an exact center, coordinate axes, and body selection."""

from dataclasses import replace

import numpy as np
from PySide6 import QtCore, QtWidgets
import build123d as cad
import pyvista as pv

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.move_point_controls import pick_move_point, populate_move_points
from UI.main.referenced_move_controls import ReferencedMoveControls, move_variables
from UI.main.timeline_preview import TimelinePreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.body_visibility import resolve_body_targets, solid_body_reference
from UI.model.feature_graph import Feature
from UI.model.referenced_move import move_frame_options
from UI.model.referenced_scale import MAX_SCALE_TARGETS, REFERENCED_SCALE, scale_geometry


class ReferencedScaleDialog(QtWidgets.QDialog):
    kind = 'scale_referenced'

    def __init__(self, owner, editing=None):
        super().__init__(owner.window)
        self.manager = manager = owner.action_manager
        self.graph = manager.parametric_graph
        self.current = owner._model_edit_baseline(manager, self.graph)
        self.editing = editing
        if editing is not None and self.graph.feature_step(editing.id) != editing:
            raise ValueError('The model changed. Reopen Scale.')
        self.prefix = self.graph.before(editing.id) if editing else self.graph
        self.source_id = editing.input_id if editing else self.prefix.latest_solid_id
        self.source = self.prefix.results.get(self.source_id)
        if self.source is None or not callable(getattr(self.source, 'solids', None)):
            raise ValueError('Create or import a solid body first.')
        self.names = self.prefix.body_names[self.source_id]
        self.bodies = tuple(self.source.solids())
        self.variables = move_variables(self.prefix)
        self.tr_text = tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        self.hidden = set(owner.hidden_extrude_body_ids() or ())
        self.start = editing or Feature.create('Scale with Reference', 'scale', {}, self.source_id)
        recipe = self.start.parameters.get(REFERENCED_SCALE, {})
        frame = recipe.get('frame')
        center = recipe.get('center', {'kind': 'coordinates', 'values': [0., 0., 0.]})
        factors = recipe.get('factors', [1.])
        self.saved_center = center if 'reference' in center else None
        self.preview = self.marker = self.candidate = self.result_shape = None
        self.picking = self.closed = False
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(tr('Edit Scale with Reference' if editing else 'Scale with Reference'))
        self.setMinimumWidth(310)

        layout = QtWidgets.QVBoxLayout(self)
        self.targets = QtWidgets.QListWidget()
        self.targets.setObjectName('scaleBodyTargets')
        self.targets.setAccessibleName(tr('Bodies to scale'))
        self.targets.setMaximumHeight(110)
        self.targets.setUniformItemSizes(True)
        selected = self.initial_targets()
        for index, name in enumerate(self.names):
            caption = tr('Body {number}').format(number=index + 1)
            item = QtWidgets.QListWidgetItem(caption, self.targets)
            item.setData(QtCore.Qt.UserRole, index)
            item.setToolTip(name)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Checked if index in selected and name not in self.hidden else QtCore.Qt.Unchecked)
            if name in self.hidden:
                item.setFlags(item.flags() & ~QtCore.Qt.ItemIsEnabled)
        layout.addWidget(self.targets)
        select = QtWidgets.QHBoxLayout()
        self.all_bodies = QtWidgets.QPushButton(tr('Select all visible bodies'))
        self.clear_bodies = QtWidgets.QPushButton(tr('Clear selection'))
        for button in (self.all_bodies, self.clear_bodies):
            button.setAutoDefault(False)
            select.addWidget(button)
        self.all_bodies.clicked.connect(lambda: self.set_targets(True))
        self.clear_bodies.clicked.connect(lambda: self.set_targets(False))
        layout.addLayout(select)

        form = self.form = QtWidgets.QFormLayout()
        self.frame = QtWidgets.QComboBox()
        self.frame.setObjectName('scaleCoordinateSpace')
        self.frame.addItem(tr('Project coordinates'), None)
        for label, choice in move_frame_options(self.prefix):
            title = tr('Component: {name}').format(name=label) if isinstance(choice, dict) else label
            self.frame.addItem(title, choice)
        self.choose(self.frame, frame, tr('Unavailable construction object'))
        form.addRow(tr('Coordinate Space'), self.frame)
        self.center = QtWidgets.QComboBox()
        self.center.setObjectName('scaleReferenceCenter')
        self.center.addItem(tr('Enter center coordinates'), 'coordinates')
        populate_move_points(self.center, self.prefix, tr, fixed=True)
        self.choose(self.center, center['kind'] if center['kind'] == 'coordinates' or 'reference' in center else center,
                    tr('Unavailable construction object'))
        form.addRow(tr('Scale center'), self.center)
        self.pick = QtWidgets.QPushButton()
        self.pick.setAutoDefault(False)
        self.pick.clicked.connect(self.toggle_pick)
        form.addRow(self.pick)
        values = center.get('values', (0., 0., 0.))
        self.xyz = tuple(self.number(value, length=True) for value in values)
        for axis, field in zip('XYZ', self.xyz, strict=True):
            form.addRow(tr('Center {axis}').format(axis=axis), field)
        self.mode = QtWidgets.QComboBox()
        self.mode.setObjectName('scaleReferenceMode')
        self.mode.addItem(tr('Uniform'), True)
        self.mode.addItem(tr('Non Uniform'), False)
        self.mode.setCurrentIndex(0 if len(factors) == 1 else 1)
        form.addRow(tr('Scale Type'), self.mode)
        self.factor = self.number(factors[0])
        self.axis_factors = tuple(self.number(value) for value in (factors * 3 if len(factors) == 1 else factors))
        form.addRow(tr('Scale factor'), self.factor)
        for axis, field in zip('XYZ', self.axis_factors, strict=True):
            form.addRow(tr('Scale factor ' + axis), field)
        self.copy = QtWidgets.QCheckBox(tr('Create Copy'))
        self.copy.setChecked(self.start.parameters.get('copy', False))
        form.addRow(self.copy)
        layout.addLayout(form)

        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.timer = QtCore.QTimer(self, singleShot=True, interval=90)
        self.timer.timeout.connect(self.review)
        self.history = TimelinePreview(manager) if editing else None
        self.source_actor = None
        try:
            if self.history is not None:
                self.history.show_solid(self.source_id, pickable=True)
                self.source_actor = self.history.actor
            else:
                self.source_actor = manager.plotter.actors.get('main_part')
            self.original_opacity = self.source_actor.GetProperty().GetOpacity() if self.source_actor is not None else 1.
            self.targets.itemChanged.connect(self.queue_review)
            self.mode.currentIndexChanged.connect(self.controls_changed)
            self.frame.currentIndexChanged.connect(self.queue_review)
            self.center.currentIndexChanged.connect(self.controls_changed)
            self.copy.toggled.connect(self.queue_review)
            for field in (self.factor, *self.xyz, *self.axis_factors):
                field.valueChanged.connect(self.queue_review)
                field.editingFinished.connect(self.queue_review)
            self.finished.connect(self.cleanup)
            self.review()
        except BaseException:
            self.cleanup()
            raise

    @staticmethod
    def choose(combo, value, unavailable_label):
        row = combo.findData(value)
        if row < 0:
            combo.addItem(unavailable_label, value)
            row = combo.count() - 1
        combo.setCurrentIndex(row)

    def number(self, value, *, length=False):
        field = ExpressionSpinBox()
        field.setDecimals(6)
        field.setKeyboardTracking(False)
        field.setRange(*((-1e6, 1e6) if length else (.0001, 1e4)))
        if length:
            field.set_length_unit(self.manager.document_units)
        field.load_parameter(value, self.variables)
        return field

    def initial_targets(self):
        if self.editing:
            return set(resolve_body_targets(self.start.parameters.get('body_targets'), self.bodies, self.names))
        chosen = {index for kind, index in self.manager.project_selection.keys() if kind == 'body'}
        if (single := self.manager.selected_body_index()) is not None:
            chosen.add(single)
        visible = {i for i, name in enumerate(self.names) if name not in self.hidden}
        return chosen & visible or (visible if len(visible) == 1 else set())

    def indices(self):
        return tuple(i for i in range(self.targets.count())
                     if self.targets.item(i).checkState() == QtCore.Qt.Checked)

    def set_targets(self, enabled):
        selectable = [self.targets.item(index) for index in range(self.targets.count())
                      if self.targets.item(index).flags() & QtCore.Qt.ItemIsEnabled]
        if enabled and len(selectable) > MAX_SCALE_TARGETS:
            self.message.setText(self.tr_text('Select no more than 24 bodies to scale.'))
            return
        with QtCore.QSignalBlocker(self.targets):
            for item in selectable:
                item.setCheckState(QtCore.Qt.Checked if enabled else QtCore.Qt.Unchecked)
        self.queue_review()

    def controls_changed(self, *_):
        self.picking = False
        self.review()

    def queue_review(self, *_):
        self.candidate = self.result_shape = None
        self.ok.setEnabled(False)
        self.timer.start()

    def can_pick(self):
        return self.center.currentData() in ('vertex', 'midpoint', 'rim_center')

    def toggle_pick(self):
        self.picking = self.can_pick() and not self.picking
        self.review()

    def cancel_geometry_pick(self):
        if not self.picking:
            return False
        self.picking = False
        self.review()
        return True

    def scene_click(self):
        if not self.picking or not self.current() or self.source_actor is None:
            return
        face, _ = self.manager._get_face_under_mouse(self.source_actor)
        try:
            self.saved_center = pick_move_point(self.manager, self.source, self.source_id, self.names,
                                                self.center.currentData(), face)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.tr_text(str(exc)))
            return
        self.picking = False
        self.review()

    def arguments(self):
        choice = self.center.currentData()
        parameter = ReferencedMoveControls.field_parameter
        if choice == 'coordinates':
            center = {'kind': 'coordinates', 'values': [parameter(field) for field in self.xyz]}
        elif self.can_pick():
            center = self.saved_center
            if center is None or center['kind'] != choice:
                raise ValueError('Select an exact Scale center.')
        else:
            center = choice
        fields = (self.factor,) if self.mode.currentData() else self.axis_factors
        refs = [solid_body_reference(self.bodies, self.names, index) for index in self.indices()]
        return {REFERENCED_SCALE: {'frame': self.frame.currentData(), 'center': center,
                                   'factors': [parameter(field) for field in fields]},
                'body_targets': refs, 'copy': self.copy.isChecked()}

    def sync_fields(self):
        coords = self.center.currentData() == 'coordinates'
        uniform = self.mode.currentData()
        for field in (self.factor, *self.xyz, *self.axis_factors):
            show = coords if field in self.xyz else uniform if field is self.factor else not uniform
            field.setEnabled(show)
            self.form.setRowVisible(field, show)
        self.form.setRowVisible(self.pick, self.can_pick())
        self.pick.setText(self.tr_text('Cancel geometry pick' if self.picking else
            'Point selected · Change' if self.saved_center is not None and
            self.saved_center['kind'] == self.center.currentData() else 'Select exact point'))

    def _remove_preview(self):
        if self.preview is not None:
            self.manager.plotter.remove_actor(self.preview, render=False)
            self.preview = None
        if self.marker is not None:
            self.manager.highlight_renderer.RemoveActor(self.marker)
            self.marker = None
        if self.source_actor is not None:
            self.source_actor.GetProperty().SetOpacity(self.original_opacity)

    def review(self):
        self.timer.stop()
        if self.closed:
            return
        self.candidate = self.result_shape = None
        self.ok.setEnabled(False)
        self._remove_preview()
        self.sync_fields()
        if not self.current():
            self.message.setText(self.tr_text('The model changed. Reopen Scale.'))
            return
        if self.picking:
            self.message.setText(self.tr_text('Click exact point geometry…'))
        else:
            try:
                self.draw_candidate()
            except (ValueError, RuntimeError) as exc:
                self.message.setText(self.tr_text(str(exc)))
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()

    def draw_candidate(self):
        from UI.model.expressions import evaluate_expression

        args = self.arguments()
        _, pivot, _ = scale_geometry(args[REFERENCED_SCALE], self.source, self.source_id, self.names,
                                     self.prefix.results, self.prefix.features,
                                     lambda value, unit: evaluate_expression(str(value), self.variables, expected=unit))
        self.marker = self.manager._highlight_geometry(pv.PolyData(np.asarray([tuple(pivot)])), '#f2a832', size=13)
        step = replace(self.start, parameters=args)
        if self.editing:
            candidate = self.graph if args == self.start.parameters else self.graph.replacing(step)
        else:
            candidate = self.graph.inserting(len(self.graph.features), (step,))
        shape = candidate.results.get(step.id)
        if shape is None:
            raise ValueError(candidate.blocked.get(step.id, 'The referenced Scale could not be rebuilt.'))
        new_blocks = candidate.blocked.keys() - self.graph.blocked.keys()
        if new_blocks:
            affected = next(step for step in candidate.features if step.id in new_blocks)
            raise ValueError(self.tr_text('This Scale would block {name}.').format(name=affected.name))
        output = shape.solids()
        indices = self.indices()
        scaled = output[-len(indices):] if self.copy.isChecked() else [output[index] for index in indices]
        if self.source_actor is not None:
            self.source_actor.GetProperty().SetOpacity(.34 * self.original_opacity)
        self.preview = self.manager.plotter.add_mesh(b123d_to_pro_mesh(cad.Part(scaled)),
            name='referenced_scale_preview', color='#54b6ca', opacity=.70,
            pickable=False, reset_camera=False, render=False)
        self.candidate, self.result_shape = candidate, shape
        self.ok.setEnabled(candidate is not self.graph)
        self.message.clear()

    def accept(self):
        for field in (self.factor, *self.xyz, *self.axis_factors):
            if field.isEnabled():
                if not field.hasAcceptableInput():
                    field.setFocus()
                    return
                field.interpretText()
        self.review()
        if self.ok.isEnabled():
            super().accept()

    def cleanup(self, *_):
        self.closed = True
        self.timer.stop()
        self._remove_preview()
        if self.history is not None:
            self.history.close()
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()
