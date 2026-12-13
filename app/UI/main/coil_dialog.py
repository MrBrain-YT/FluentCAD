"""Transactional Solid Coil editor, with exact previews and timeline replay."""
from dataclasses import replace

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.operation_fields import compact_form, operation_heading
from UI.main.timeline_preview import TimelinePreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.coil import COIL_KIND, WORLD_COIL_PLANES, coil_dimensions
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.pipe_component import install_component_result


_COIL_FIELDS = {
    'turns_height': ('turns', 'height'),
    'turns_pitch': ('turns', 'pitch'),
    'height_pitch': ('height', 'pitch'),
}


class CoilDialog(QtWidgets.QDialog):
    kind = COIL_KIND

    def __init__(self, manager, parent=None, *, editing=None, hidden_body_ids=(), translate=None):
        super().__init__(parent)
        self.manager = manager
        self.graph = manager.parametric_graph
        self.editing = editing
        self.component_occurrence = manager.active_component_occurrence
        if editing is not None and (self.graph is None or self.component_occurrence is not None):
            raise ValueError('Activate Root before editing a saved Coil.')
        if self.graph is None and manager.current_part is not None:
            raise ValueError('Open a parametric document before adding a Coil to existing stock.')
        self.original = self.graph if self.graph is not None else FeatureGraph([])
        self.source = self.original.before(editing.id) if editing else self.original
        self.base_id = self.source.latest_solid_id
        self.feature = editing or Feature.create('Coil', COIL_KIND, {}, self.base_id)
        self.candidate = self.result_shape = self.preview = None
        self.hidden = frozenset(hidden_body_ids)
        self._closed = False
        self.translate = translate if callable(translate) else lambda text: text
        tr = self.translate
        self.setWindowTitle(tr('Edit Coil' if editing else 'Coil'))
        self.setMinimumWidth(300)
        saved = self.feature.parameters
        axis = saved.get('coil_axis', {'kind': 'world', 'plane': 'XY'})
        values = self.source.values_for()
        self.controls = {}
        self.lengths = []
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(8, 7, 8, 7)
        self.form = form = compact_form()
        layout.addLayout(form)

        def choice(key, label, options, value):
            field = QtWidgets.QComboBox(self)
            field.setAccessibleName(tr(label))
            for title, payload in options:
                field.addItem(title, payload)
            selected = field.findData(value)
            if selected < 0:
                field.addItem(tr('Unavailable saved selection'), value)
                selected = field.count() - 1
            field.setCurrentIndex(selected)
            self.controls[key] = field
            form.addRow(tr(label), field)
            return field

        def number(key, title, default, limits=(.001, 100000.), *, unit=True):
            control = ExpressionSpinBox(self)
            control.setAccessibleName(tr(title))
            control.setKeyboardTracking(False)
            control.setDecimals(5)
            control.setRange(*limits)
            control.load_parameter(saved.get(key, default), values)
            if unit:
                control.set_length_unit(manager.document_units)
                self.lengths.append(control)
            self.controls[key] = control
            form.addRow(tr(title), control)
            return control

        def check(key, title):
            field = QtWidgets.QCheckBox(tr(title), self)
            field.setChecked(bool(saved.get(key)))
            self.controls[key] = field
            form.addRow(field)
            return field

        axes = [(label, {'kind': 'world', 'plane': label}) for label in WORLD_COIL_PLANES]
        axes.extend((feature.name, {'kind': 'datum', 'feature_id': feature.id}) for feature in self.source.features
                    if isinstance(self.source.results.get(feature.id), (cad.Plane, cad.Axis)))
        choice('coil_axis', 'Placement Plane / Axis', axes, axis)
        number('center_u', 'Center U', 0., (-100000., 100000.))
        number('center_v', 'Center V', 0., (-100000., 100000.))
        check('reverse_axis', 'Flip axis direction')
        form.addRow(operation_heading(tr('Coil Shape')))
        choice('coil_mode', 'Type', [(tr('Revolution and Height'), 'turns_height'),
                                     (tr('Revolution and Pitch'), 'turns_pitch'),
                                     (tr('Height and Pitch'), 'height_pitch')], saved.get('coil_mode', 'turns_height'))
        number('diameter', 'Diameter', 20.)
        number('turns', 'Revolutions', 3., (.05, 40.), unit=False)
        number('height', 'Height', 15.)
        number('pitch', 'Pitch', 5.)
        number('taper', 'Taper Angle', 0., (-40., 40.), unit=False).setSuffix('°')
        choice('left', 'Rotation', [(tr('Counterclockwise'), False), (tr('Clockwise'), True)],
               saved.get('left', False))
        choice('section', 'Section', [(tr('Circular'), 'round'), (tr('Square'), 'square'),
                                      (tr('Triangular (External)'), 'triangle_outward'),
                                      (tr('Triangular (Internal)'), 'triangle_inward')], saved.get('section', 'round'))
        choice('section_position', 'Section Position', [(tr('Inside'), 'inside'), (tr('On Center'), 'center'),
                                                        (tr('Outside'), 'outside')],
               saved.get('section_position', 'center'))
        number('section_size', 'Section Size', 2.)
        self.dimensions = QtWidgets.QLabel()
        self.dimensions.setProperty('role', 'muted')
        form.addRow(self.dimensions)
        choices = [(tr('New Body'), 'new_body')]
        if self.component_occurrence is None:
            if not editing:
                choices.append((tr('New Component'), 'new_component'))
            if self.base_id is not None:
                choices.extend((tr(label), key) for label, key in (('Join', 'join'), ('Cut', 'cut'), ('Intersect', 'intersect')))
        self.operation = choice('operation', 'Operation', choices, saved.get('operation', 'new_body'))
        self.component_name = QtWidgets.QLineEdit(self)
        self.component_name.setMaxLength(80)
        self.component_name.setPlaceholderText(tr('Coil Component'))
        form.addRow(tr('Component Name'), self.component_name)
        self.bodies = QtWidgets.QListWidget(self)
        self.bodies.setMaximumHeight(100)
        self.bodies.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
        self.names = self.source.body_names.get(self.base_id, ())
        selected = set(saved.get('coil_targets', ()))
        if not editing:
            body_index = manager.selected_body_index()
            if body_index is not None and 0 <= body_index < len(self.names) and self.names[body_index] not in self.hidden:
                selected.add(self.names[body_index])
        for index, name in enumerate(self.names, 1):
            if name is None or self.names.count(name) != 1:
                continue
            row = QtWidgets.QListWidgetItem(tr('Body') + f' {index}')
            row.setData(QtCore.Qt.ItemDataRole.UserRole, name)
            row.setFlags(row.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
            row.setCheckState(QtCore.Qt.CheckState.Checked if name in selected else QtCore.Qt.CheckState.Unchecked)
            self.bodies.addItem(row)
            row.setHidden(name in self.hidden and name not in selected)
        form.addRow(tr('Affected Bodies'), self.bodies)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok
                                                  | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        self.ok = self.buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(110)
        self.timer.timeout.connect(self.refresh)
        self.mode = self.controls['coil_mode'].currentData()
        self.controls['coil_mode'].currentIndexChanged.connect(self.change_mode)
        for key, field in self.controls.items():
            if key == 'coil_mode':
                continue
            signal = (field.currentIndexChanged if isinstance(field, QtWidgets.QComboBox)
                      else field.toggled if isinstance(field, QtWidgets.QCheckBox) else field.valueChanged)
            signal.connect(self.schedule)
        self.component_name.textChanged.connect(self.schedule)
        self.bodies.itemChanged.connect(self.schedule)
        self.history = TimelinePreview(manager, graph=self.source) if editing else None
        if self.history is not None:
            self.history.show_solid(self.base_id)
        self.parent_actor = self.history.actor if self.history is not None else manager.plotter.actors.get('main_part')
        self.original_visibility = self.parent_actor.GetVisibility() if self.parent_actor is not None else False
        self.finished.connect(self.cleanup)
        self.refresh()

    def change_mode(self, *_):
        old = self.mode
        self.mode = self.controls['coil_mode'].currentData()
        try:
            dims = coil_dimensions(old, **{key: self.controls[key].value() for key in _COIL_FIELDS[old]})
        except ValueError:
            pass
        else:
            for key in set(_COIL_FIELDS[self.mode]) - set(_COIL_FIELDS[old]):
                field = self.controls[key]
                with QtCore.QSignalBlocker(field):
                    field.load_parameter(getattr(dims, key), field.variables)
        self.schedule()

    def sync_rows(self):
        operation = self.operation.currentData()
        self.form.setRowVisible(self.bodies, operation in ('join', 'cut', 'intersect'))
        self.form.setRowVisible(self.component_name, operation == 'new_component')
        keys = _COIL_FIELDS[self.controls['coil_mode'].currentData()]
        for key in ('turns', 'height', 'pitch'):
            self.form.setRowVisible(self.controls[key], key in keys)
        return keys

    def schedule(self, *_):
        self.sync_rows()
        self.ok.setEnabled(False)
        self.result_shape = self.candidate = None
        self.timer.start()

    def update_body_visibility(self, hidden):
        self.hidden = frozenset(hidden or ())
        for index in range(self.bodies.count()):
            row = self.bodies.item(index)
            identity = row.data(QtCore.Qt.ItemDataRole.UserRole)
            keep = self.editing is not None and identity in self.editing.parameters.get('coil_targets', ())
            row.setHidden(identity in self.hidden and not keep)
        self.schedule()

    def parameters(self):
        def number(key):
            field = self.controls[key]
            expression = field.stored_expression()
            return expression if expression is not None else field.value()

        mode = self.controls['coil_mode'].currentData()
        operation = self.operation.currentData()
        parameters = {key: self.controls[key].currentData() for key in
                      ('coil_mode', 'coil_axis', 'section', 'section_position', 'left')}
        parameters.update({key: number(key) for key in
                           ('center_u', 'center_v', 'diameter', 'section_size', 'taper', *_COIL_FIELDS[mode])})
        parameters.update(reverse_axis=self.controls['reverse_axis'].isChecked(), base_id=self.base_id,
                          operation='new_body' if operation == 'new_component' else operation)
        if operation in ('join', 'cut', 'intersect'):
            parameters['coil_targets'] = [row.data(QtCore.Qt.ItemDataRole.UserRole) for row in
                                          (self.bodies.item(i) for i in range(self.bodies.count()))
                                          if not row.isHidden() and row.checkState() == QtCore.Qt.CheckState.Checked]
            count = len(parameters['coil_targets'])
            if count == 0 or operation == 'join' and count != 1:
                raise ValueError('Select exactly one body for Join.' if operation == 'join' else 'Select affected bodies.')
        return parameters

    def refresh(self):
        if self._closed:
            return
        self.timer.stop()
        self.result_shape = self.candidate = None
        self.ok.setEnabled(False)
        plotter = self.manager.plotter
        if self.preview is not None:
            plotter.remove_actor(self.preview, render=False)
            self.preview = None
        if self.parent_actor is not None:
            self.parent_actor.SetVisibility(self.original_visibility)
        keys = self.sync_rows()
        mode = self.controls['coil_mode'].currentData()
        operation = self.operation.currentData()
        try:
            dims = coil_dimensions(mode, **{key: self.controls[key].value() for key in keys})
            unit = self.manager.document_units
            factor = LENGTH_UNITS[unit]
            self.dimensions.setText(f'{dims.turns:.5g} rev · {dims.height / factor:.5g} {unit} · '
                                    f'{dims.pitch / factor:.5g} {unit}/rev')
            feature = replace(self.feature, parameters=self.parameters(), input_id=self.base_id)
            if self.editing is not None:
                candidate = self.original.replacing(feature)
            elif feature.parameters['operation'] == 'new_body':
                candidate = install_component_result(self.original, feature, occurrence=self.component_occurrence,
                        create_name=self.component_name.text() if operation == 'new_component' else None)
            else:
                candidate = self.original.inserting(len(self.original.features), [feature])
            if feature.id not in candidate.results:
                raise ValueError(candidate.blocked.get(feature.id, 'The Coil has no valid result.'))
            result = candidate.results[feature.id]
            # Fresh coils over existing stock show only the real new body so
            # body appearance, hidden stock and camera stay undisturbed.
            show = result
            if self.editing is None and feature.parameters['operation'] == 'new_body':
                show = result.solids()[-1]
            else:
                if self.hidden:
                    identities = candidate.body_names.get(feature.id, ())
                    visible = [body for body, name in zip(result.solids(), identities, strict=True)
                               if name not in self.hidden]
                    if not visible:
                        raise ValueError('The Coil preview has no visible resulting bodies.')
                    show = cad.Part(visible)
                if self.parent_actor is not None:
                    self.parent_actor.SetVisibility(False)
            self.preview = plotter.add_mesh(b123d_to_pro_mesh(show, .01, .1), name='coil_preview', color='#51b4de',
                                            opacity=.78, pickable=False, reset_camera=False, render=False)
            self.candidate, self.result_shape = candidate, result
            self.message.clear()
        except (ValueError, RuntimeError) as exc:
            self.dimensions.clear()
            self.message.setText(str(exc))
            if self.parent_actor is not None:
                self.parent_actor.SetVisibility(self.original_visibility)
        self.ok.setEnabled(self.candidate is not None)
        if self.manager.current_part is None and self.preview is not None:
            plotter.reset_camera(render=False, bounds=self.preview.bounds)
        plotter.render()

    def accept(self):
        if self.timer.isActive():
            self.timer.stop()
            self.refresh()
        if self.candidate is not None:
            super().accept()

    def cleanup(self, *_):
        self._closed = True
        self.timer.stop()
        plotter = self.manager.plotter
        if self.preview is not None:
            plotter.remove_actor(self.preview, render=False)
            self.preview = None
        if self.history is not None:
            self.history.close()
        elif self.parent_actor is not None:
            self.parent_actor.SetVisibility(self.original_visibility)
        plotter.render()
