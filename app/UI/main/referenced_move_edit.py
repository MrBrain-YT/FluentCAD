"""Review and relink a Move recipe at its original solid and time in history."""

from dataclasses import replace

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.move_point_controls import MovePointControls
from UI.main.move_axis_cue import MoveAxisCue
from UI.main.referenced_move_controls import (
    GEOMETRY_LABELS, ReferencedMoveControls, move_variables, populate_move_axes,
)
from UI.main.timeline_preview import TimelinePreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.body_visibility import resolve_body_targets
from UI.model.component_spatial_pattern import spatial_axis_reference
from UI.model.referenced_move import REFERENCED_MOVE, move_dependencies, move_frame_options, resolve_move_axis


class ReferencedMoveEditDialog(QtWidgets.QDialog):
    kind = 'move'

    def __init__(self, owner, feature):
        super().__init__(owner.window)
        self.manager = manager = owner.action_manager
        self.graph = manager.parametric_graph
        self.current = owner._model_edit_baseline(manager, self.graph)
        self.feature = self.graph.feature_step(feature.id)
        if self.feature != feature:
            raise ValueError('The model changed. Reopen Move/Copy.')
        self.prefix = self.graph.before(feature.id)
        self.source_id = feature.input_id
        self.source = self.prefix.results.get(self.source_id)
        if self.source is None or not callable(getattr(self.source, 'solids', None)):
            raise ValueError('The original Move source is unavailable.')
        self.names = self.prefix.body_names[self.source_id]
        self.bodies = tuple(self.source.solids())
        self.indices = resolve_body_targets(feature.parameters.get('body_targets'), self.bodies, self.names)
        self.faces = tuple(self.source.faces())
        self.edges = tuple(self.source.edges())
        self.tr_text = tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
        recipe = feature.parameters.get(REFERENCED_MOVE)
        move_dependencies(recipe)
        self.mode = recipe['mode']
        self.saved_axis = recipe.get('axis')

        self.variables = move_variables(self.prefix)
        self.closed = False
        self.picking = None
        self.preview = self.candidate = self.result_shape = None
        self.axis_cue = MoveAxisCue(manager)
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(tr('Edit Referenced Move'))
        self.setMinimumWidth(310)

        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        layout.addLayout(form)
        bodies = QtWidgets.QLabel(', '.join(self.names[index] for index in self.indices))
        bodies.setTextFormat(QtCore.Qt.PlainText)
        bodies.setWordWrap(True)
        form.addRow(tr('Moving bodies'), bodies)
        self.axis = self.frame = self.reverse = self.points = self.pick = None
        self.fields = ()
        if self.mode == 'axis':
            self.axis = QtWidgets.QComboBox()
            self.axis.setObjectName('editMoveRotationAxis')
            populate_move_axes(self.axis, self.prefix, tr)
            match = self.saved_axis['kind']
            self.choose(self.axis, match if match in GEOMETRY_LABELS else self.saved_axis,
                        tr('Unavailable construction object'))
            form.addRow(tr('Rotation support'), self.axis)
            self.pick = QtWidgets.QPushButton()
            form.addRow(tr('Axis geometry'), self.pick)
            self.reverse = QtWidgets.QCheckBox(tr('Reverse axis'))
            self.reverse.setChecked(recipe['reverse'])
            self.fields = (self.number(recipe['angle'], angle=True),)
            form.addRow(tr('Rotation angle'), self.fields[0])
            form.addRow(self.reverse)
            self.axis.currentIndexChanged.connect(self.change_axis)
            self.reverse.toggled.connect(self.queue_review)
        else:
            if self.mode != 'points':
                self.frame = QtWidgets.QComboBox()
                self.frame.setObjectName('editMoveCoordinateSpace')
                if self.mode == 'position':
                    self.frame.addItem(tr('Project coordinates'), None)
                for label, frame in move_frame_options(self.prefix):
                    prefix = tr('Component: {name}').format(name=label) if isinstance(frame, dict) else label
                    self.frame.addItem(prefix, frame)
                self.choose(self.frame, recipe['frame'], tr('Unavailable construction object'))
                form.addRow(tr('Coordinate Space'), self.frame)
                self.fields = tuple(self.number(value) for value in recipe['values'])
                for axis, field in zip('XYZ', self.fields, strict=True):
                    form.addRow(tr('Local {axis}').format(axis=axis), field)
                self.frame.currentIndexChanged.connect(self.queue_review)
            if self.mode in ('points', 'position'):
                self.points = MovePointControls(form, self.prefix, tr, request=self.change_point,
                                                select=self.toggle_pick, clear=self.clear_point)
                origin = recipe['origin']
                if origin.get('kind') == 'vertex' and 'reference' not in origin:
                    origin = {'kind': 'vertex', 'reference': origin}
                self.points.restore('source', origin)
                self.points.restore('destination', recipe.get('destination'))
        for field in self.fields:
            field.valueChanged.connect(self.queue_review)
            field.editingFinished.connect(self.queue_review)
        if self.pick is not None:
            self.pick.clicked.connect(lambda: self.toggle_pick('axis'))
        self.message = QtWidgets.QLabel()
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.timer = QtCore.QTimer(self, singleShot=True, interval=80)
        self.timer.timeout.connect(self.review)
        self.history = TimelinePreview(manager)
        try:
            self.history.show_solid(self.source_id, pickable=True)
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

    def number(self, value, *, angle=False):
        widget = ExpressionSpinBox()
        limit = 360. if angle else 1.e6
        widget.setRange(-limit, limit)
        widget.setDecimals(3 if angle else 6)
        widget.setKeyboardTracking(False)
        if angle:
            widget.setSuffix('°')
        else:
            widget.set_length_unit(self.manager.document_units)
        widget.load_parameter(value, self.variables)
        return widget

    def axis_kind(self):
        choice = self.axis.currentData() if self.axis is not None else None
        return choice if isinstance(choice, str) else None

    def toggle_pick(self, role):
        self.picking = None if self.picking == role else role
        self.review()

    def cancel_geometry_pick(self):
        if self.picking is None:
            return False
        self.picking = None
        self.review()
        return True

    def change_axis(self, _index):
        self.picking = None
        self.review()

    def change_point(self, role):
        self.points.saved[role] = None
        self.picking = None
        self.review()

    def clear_point(self, role):
        self.points.saved[role] = None
        self.picking = role
        self.review()

    def scene_click(self):
        if self.picking is None or not self.current() or self.history.actor is None:
            return
        try:
            if self.picking != 'axis':
                self.points.pick(self.manager, self.source, self.source_id, self.names, self.picking, self.indices,
                                 copying=self.feature.parameters.get('copy', False), actor=self.history.actor)
            else:
                face_index, _ = self.manager._get_face_under_mouse(self.history.actor)
                if not 0 <= face_index < len(self.faces):
                    return
                face = self.faces[face_index]
                kind = self.axis_kind()
                if kind in ('line', 'circle'):
                    local = face.edges()
                    geometry = cad.GeomType.LINE if kind == 'line' else cad.GeomType.CIRCLE
                    candidates = [i for i, edge in enumerate(self.edges) if edge.geom_type == geometry
                                  and (kind == 'line' or edge.is_closed) and any(edge.is_same(item) for item in local)]
                    index = self.manager._nearest_edge(self.edges, candidates)
                else:
                    index = face_index if kind == 'cylinder' else None
                if index is None:
                    raise ValueError('Select the requested axis geometry on a visible body.')
                self.saved_axis = spatial_axis_reference(self.source, self.source_id, self.names, kind, index)
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.tr_text(str(exc)))
            return
        self.picking = None
        self.review()

    def arguments(self):
        values = [ReferencedMoveControls.field_parameter(field) for field in self.fields]
        if self.mode == 'axis':
            axis = self.axis.currentData()
            kind = self.axis_kind()
            if kind is not None:
                if self.saved_axis.get('kind') != kind:
                    raise ValueError('Select the requested axis geometry on a visible body.')
                axis = self.saved_axis
            recipe = {'mode': self.mode, 'axis': axis, 'angle': values[0], 'reverse': self.reverse.isChecked()}
        elif self.mode == 'points':
            recipe = {'mode': self.mode, 'origin': self.points.argument('source'),
                      'destination': self.points.argument('destination')}
        else:
            recipe = {'mode': self.mode, 'frame': self.frame.currentData(), 'values': values}
            if self.mode == 'position':
                origin = self.points.argument('source')
                legacy = self.feature.parameters[REFERENCED_MOVE]['origin']
                recipe['origin'] = legacy if legacy == origin.get('reference') else origin
        return {**self.feature.parameters, REFERENCED_MOVE: recipe}

    def queue_review(self, *_):
        self.candidate = self.result_shape = None
        self.ok.setEnabled(False)
        self.timer.start()

    def _remove_preview(self):
        if self.preview is not None:
            self.manager.plotter.remove_actor(self.preview, render=False)
            self.preview = None
        if self.history.actor is not None:
            self.history.actor.GetProperty().SetOpacity(1.)

    def review(self):
        self.timer.stop()
        if self.closed:
            return
        self.ok.setEnabled(False)
        self.candidate = self.result_shape = None
        self._remove_preview()
        if self.pick is not None:
            self.pick.setVisible(self.axis_kind() in GEOMETRY_LABELS)
            self.pick.setText(self.tr_text('Cancel geometry pick' if self.picking == 'axis' else 'Select axis geometry'))
        if not self.current():
            self.message.setText(self.tr_text('The model changed. Reopen Move/Copy.'))
            return
        if self.points is not None:
            self.points.sync(active=True, destination=self.mode == 'points', picking=self.picking, available=True)
            self.points.show(self.manager, self.source, self.source_id, self.names,
                             roles=('source', 'destination') if self.mode == 'points' else ('source',))
        if self.picking is not None:
            self.axis_cue.clear()
            self.message.setText(self.tr_text('Select the requested axis geometry on a visible body.' if self.picking == 'axis'
                                              else 'Click exact point geometry…'))
        else:
            try:
                args = self.arguments()
                if self.mode == 'axis':
                    recipe = args[REFERENCED_MOVE]
                    axis = resolve_move_axis(recipe['axis'], self.source, self.source_id, self.names,
                                             self.prefix.results, self.prefix.features)
                    self.axis_cue.show(axis, self.source, recipe['reverse'])
                changed = args != self.feature.parameters
                candidate = self.graph.replacing(replace(self.feature, parameters=args)) if changed else self.graph
                after = candidate.results.get(self.feature.id)
                if after is None:
                    raise ValueError(candidate.blocked.get(self.feature.id, 'The referenced Move could not be rebuilt.'))
                newly_blocked = candidate.blocked.keys() - self.graph.blocked.keys()
                if newly_blocked:
                    step = next(item for item in candidate.features if item.id in newly_blocked)
                    raise ValueError(self.tr_text('This Move would block {name}.').format(name=step.name))
                result = tuple(after.solids())
                copying = bool(args['copy'])
                expected = len(self.bodies) + (len(self.indices) if copying else 0)
                if len(result) != expected or candidate.body_names[self.feature.id] != self.graph.body_names.get(
                        self.feature.id, candidate.body_names[self.feature.id]):
                    raise ValueError('The referenced Move would change body identities.')
                moved = result[-len(self.indices):] if copying else [result[i] for i in self.indices]
                actor = self.history.actor
                if actor is not None:
                    actor.GetProperty().SetOpacity(.34)
                self.preview = self.manager.plotter.add_mesh(b123d_to_pro_mesh(cad.Part(moved)),
                    name='referenced_move_edit_preview', color='#54b6ca', opacity=.70,
                    pickable=False, reset_camera=False, render=False)
                self.candidate, self.result_shape = candidate, after
                self.ok.setEnabled(changed)
                self.message.clear()
            except (ValueError, RuntimeError) as exc:
                self.axis_cue.clear()
                self.message.setText(self.tr_text(str(exc)))
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()

    def accept(self):
        for field in self.fields:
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
        self.axis_cue.clear()
        self._remove_preview()
        if self.points is not None:
            self.points.clear(self.manager)
        self.history.close()
        self.manager.refresh_camera_clipping()
        self.manager.plotter.render()
