"""Transactional Solid Coil editor, with exact previews and timeline replay."""
from dataclasses import replace
from math import isclose

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.operation_fields import CheckedSelectionInput, preview_checkbox
from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.operation_fields import SelectionInput, compact_form, operation_heading
from UI.main.timeline_preview import TimelinePreview
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.coil import COIL_KIND, WORLD_COIL_PLANES, coil_dimensions
from UI.model.coil_reference import (COIL_PHASE, COIL_REFERENCE_DIAMETER, MODEL_COIL_AXIS,
                                     resolve_model_coil_axis, serialize_coil_axis)
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.flat_spiral import SPIRAL_MODE, SpiralDimensions
from UI.model.component_coil_scope import COMPONENT_COIL_TARGET
from UI.model.component_extrude_scope import active_extrude_targets
from UI.model.pipe_component import install_component_result


_COIL_FIELDS = {
    'turns_height': ('turns', 'height'),
    'turns_pitch': ('turns', 'pitch'),
    'height_pitch': ('height', 'pitch'),
    SPIRAL_MODE: ('turns', 'radial_pitch'),
}


class CoilDialog(QtWidgets.QDialog):
    kind = COIL_KIND

    def __init__(self, manager, parent=None, *, editing=None, hidden_body_ids=(), translate=None):
        super().__init__(parent)
        self.manager = manager
        self.graph = manager.parametric_graph
        self.editing = editing
        self.component_occurrence = manager.active_component_occurrence
        if editing is not None and self.graph is None:
            raise ValueError('Open the original model before editing a saved Coil.')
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
        self.saved_component_target=saved.get(COMPONENT_COIL_TARGET)
        if editing and self.component_occurrence is not None and (
                self.saved_component_target is None or self.saved_component_target['occurrence']!=self.component_occurrence):
            raise ValueError('Activate Root or the original owner before editing this Coil.')
        occurrence=self.saved_component_target['occurrence'] if self.saved_component_target else self.component_occurrence
        self.component_targets=active_extrude_targets(self.source,occurrence) if self.base_id and occurrence is not None else ()
        self.component_boolean=bool(self.saved_component_target or (editing is None and self.component_targets))
        axis = saved.get('coil_axis', {'kind': 'world', 'plane': 'XY'})
        values = self.source.values_for()
        self.stock = self.source.results.get(self.base_id)
        self.names = self.source.body_names.get(self.base_id, ())
        self.model_axis = axis if isinstance(axis, dict) and axis.get('kind') == MODEL_COIL_AXIS else None
        self.picking_axis = False
        if self.stock is not None and not editing:
            self.model_axis = self.preselected_axis()
        if self.model_axis is not None:
            axis = MODEL_COIL_AXIS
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
        if self.stock is not None or self.model_axis is not None:
            axes.append((tr('Model Face / Rim'), MODEL_COIL_AXIS))
        choice('coil_axis', 'Placement Plane / Axis', axes, axis)
        self.axis_pick = SelectionInput(tr('Coil axis'), self.toggle_axis_pick, self.clear_axis_pick)
        form.addRow(tr('Coil axis'), self.axis_pick)
        choice('support_end', 'Start Plane', [(tr('Start Rim'), 'start'), (tr('End Rim'), 'end')],
               self.model_axis.get('end', 'start') if self.model_axis else 'start')
        number('center_u', 'Center U', 0., (-100000., 100000.))
        number('center_v', 'Center V', 0., (-100000., 100000.))
        check('reverse_axis', 'Flip axis direction')
        form.addRow(operation_heading(tr('Coil Shape')))
        choice('coil_mode', 'Type', [(tr('Revolution and Height'), 'turns_height'),
                                     (tr('Revolution and Pitch'), 'turns_pitch'),
                                     (tr('Height and Pitch'), 'height_pitch'),
                                     (tr('Flat Spiral'), SPIRAL_MODE)], saved.get('coil_mode', 'turns_height'))
        number('diameter', 'Diameter', 20.)
        linked = check('use_reference_diameter', 'Use Support Diameter')
        linked.setChecked(COIL_REFERENCE_DIAMETER in saved)
        number(COIL_REFERENCE_DIAMETER, 'Diameter Adjustment', 0., (-100000., 100000.))
        number(COIL_PHASE, 'Start Angle', 0., (-360., 360.), unit=False).setSuffix('°')
        number('turns', 'Revolutions', 3., (.05, 40.), unit=False)
        number('height', 'Height', 15.)
        number('pitch', 'Pitch', 5.)
        number('radial_pitch', 'Radial Pitch', 5., (.001, 10000.))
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
        choices = [] if self.saved_component_target else [(tr('New Body'), 'new_body')]
        if self.component_occurrence is None and not editing:
            choices.append((tr('New Component'), 'new_component'))
        if self.base_id is not None and (self.component_occurrence is None or self.component_boolean):
            choices.extend((tr(label), key) for label,key in (('Join','join'),('Cut','cut'),('Intersect','intersect')))
        self.operation=choice('operation','Operation',choices,saved.get('operation','new_body'))
        self.component_target=QtWidgets.QComboBox(self)
        self.component_target.setObjectName('coil-component-target')
        self.component_target.addItem(tr('Select a reviewed component body'),None)
        for index,record in self.component_targets:
            self.component_target.addItem(tr('Body {number}').format(number=index+1),record)
        if self.saved_component_target:
            self.component_target.setCurrentIndex(max(0,self.component_target.findData(self.saved_component_target)))
        elif len(self.component_targets)==1:
            self.component_target.setCurrentIndex(1)
        form.addRow(tr('Owned body'),self.component_target)
        self.component_name = QtWidgets.QLineEdit(self)
        self.component_name.setMaxLength(80)
        self.component_name.setPlaceholderText(tr('Coil Component'))
        form.addRow(tr('Component Name'), self.component_name)
        self.bodies = QtWidgets.QListWidget(self)
        self.bodies.setMaximumHeight(100)
        self.bodies.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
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
        self.body_input = CheckedSelectionInput(self, tr, 'Affected bodies', self.bodies, self.refresh)
        form.addRow(tr('Affected bodies'), self.body_input)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        self.show_preview = preview_checkbox(self, tr, self.refresh)
        layout.addWidget(self.show_preview)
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
        self.controls['coil_axis'].currentIndexChanged.connect(self.end_axis_pick)
        for key, field in self.controls.items():
            if key == 'coil_mode':
                continue
            signal = (field.currentIndexChanged if isinstance(field, QtWidgets.QComboBox)
                      else field.toggled if isinstance(field, QtWidgets.QCheckBox) else field.valueChanged)
            signal.connect(self.schedule)
        self.component_name.textChanged.connect(self.schedule)
        self.bodies.itemChanged.connect(self.schedule)
        self.component_target.currentIndexChanged.connect(self.schedule)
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
        # Do not replace saved helical heights/pitches with unrelated flat
        # spiral dimensions. Common fields, including formulas, survive.
        if old != SPIRAL_MODE and self.mode != SPIRAL_MODE:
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

    def model_axis_selected(self):
        return self.controls['coil_axis'].currentData() == MODEL_COIL_AXIS

    def axis_spec(self):
        if not self.model_axis_selected():
            return self.controls['coil_axis'].currentData()
        if self.model_axis is None:
            raise ValueError('Select a complete round face or circular rim for the Coil axis.')
        return {**self.model_axis, 'end': (self.controls['support_end'].currentData()
                if self.model_axis['geometry']['kind'] == 'face' else 'start')}

    def _visible_axis(self, kind, index, end='start'):
        ref = serialize_coil_axis(self.base_id, self.stock, self.names, kind, index, end=end)
        if ref['geometry']['body_id'] in self.hidden:
            raise ValueError('Show the support body before selecting the Coil axis.')
        return ref

    def preselected_axis(self):
        edges = self.manager.selected_edge_indices
        faces = self.manager.selected_face_ids
        if len(edges) + len(faces) != 1:
            return None
        kind = 'edge' if edges else 'face'
        index = next(iter(edges or faces))
        try:
            return self._visible_axis(kind, index)
        except (ValueError, RuntimeError):
            return None

    def toggle_axis_pick(self):
        if self.picking_axis:
            self.end_axis_pick()
            self.schedule()
            return
        if self.stock is None or self.parent_actor is None:
            return
        self.picking_axis = True
        self.original_pickability = self.parent_actor.GetPickable()
        self.parent_actor.SetPickable(True)
        self.schedule()

    def end_axis_pick(self, *_):
        if self.picking_axis:
            self.picking_axis = False
            if self.parent_actor is not None:
                self.parent_actor.SetPickable(self.original_pickability)

    def clear_axis_pick(self):
        self.end_axis_pick()
        self.model_axis = None
        self.schedule()

    def scene_click(self):
        if not self.picking_axis or not self.model_axis_selected():
            return
        index, _ = self.manager._get_face_under_mouse(self.parent_actor)
        if index < 0:
            return
        try:
            self.model_axis = self._visible_axis('face', index, self.controls['support_end'].currentData())
        except (ValueError, RuntimeError) as exc:
            self.message.setText(self.translate(str(exc)))
            return
        self.end_axis_pick()
        self.refresh()

    def sync_rows(self):
        operation = self.operation.currentData()
        self.form.setRowVisible(self.body_input,operation in ('join','cut','intersect') and not self.component_boolean)
        self.form.setRowVisible(self.component_target,operation in ('join','cut','intersect') and self.component_boolean)
        self.form.setRowVisible(self.component_name, operation == 'new_component')
        on_model = self.model_axis_selected()
        picked = self.model_axis is not None
        self.form.setRowVisible(self.axis_pick, on_model)
        self.axis_pick.set_selection(self.translate(
            'Click a round face' if self.picking_axis else 'Coil axis selected' if picked else 'Select round face'),
            picked, picking=self.picking_axis)
        self.form.setRowVisible(self.controls['support_end'], on_model and picked and self.model_axis['geometry']['kind'] == 'face')
        self.form.setRowVisible(self.controls['use_reference_diameter'], on_model)
        linked = on_model and self.controls['use_reference_diameter'].isChecked()
        self.form.setRowVisible(self.controls[COIL_REFERENCE_DIAMETER], linked)
        self.form.setRowVisible(self.controls['diameter'], not linked)
        mode = self.controls['coil_mode'].currentData()
        keys = _COIL_FIELDS[mode]
        self.form.setRowVisible(self.controls['taper'], mode != SPIRAL_MODE)
        self.controls['turns'].setToolTip(self.translate('Flat spiral supports 0.05–8 turns.') if mode == SPIRAL_MODE else '')
        self.form.labelForField(self.controls['diameter']).setText(
            self.translate('Initial Diameter' if mode == SPIRAL_MODE else 'Diameter'))
        for key in ('turns', 'height', 'pitch', 'radial_pitch'):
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
                      ('coil_mode', 'section', 'section_position', 'left')}
        parameters['coil_axis'] = self.axis_spec()
        parameters.update({key: number(key) for key in
                           ('center_u', 'center_v', 'diameter', 'section_size', *_COIL_FIELDS[mode])})
        if mode != SPIRAL_MODE:
            parameters['taper'] = number('taper')
        if self.model_axis_selected() and self.controls['use_reference_diameter'].isChecked():
            parameters[COIL_REFERENCE_DIAMETER] = number(COIL_REFERENCE_DIAMETER)
        angle = number(COIL_PHASE)
        if isinstance(angle, str) or not isclose(angle, 0., abs_tol=1.e-10):
            parameters[COIL_PHASE] = angle
        parameters.update(reverse_axis=self.controls['reverse_axis'].isChecked(), base_id=self.base_id,
                          operation='new_body' if operation == 'new_component' else operation)
        if operation in ('join','cut','intersect') and self.component_boolean:
            record=self.component_target.currentData()
            if not record:
                raise ValueError('Select a reviewed component body')
            parameters[COMPONENT_COIL_TARGET]=record
        elif operation in ('join', 'cut', 'intersect'):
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
        if self.picking_axis:
            self.message.setText(self.translate('Click a round face. To use a circular rim, select it before opening Coil.'))
            self.dimensions.clear()
            plotter.render()
            return
        try:
            dims = coil_dimensions(mode, **{key: self.controls[key].value() for key in keys})
            unit = self.manager.document_units
            factor = LENGTH_UNITS[unit]
            if isinstance(dims, SpiralDimensions):
                self.dimensions.setText(self.translate('{turns} rev · radial growth {growth} {unit}').format(
                    turns=f'{dims.turns:.5g}', growth=f'{dims.growth / factor:.5g}', unit=unit))
            else:
                self.dimensions.setText(f'{dims.turns:.5g} rev · {dims.height / factor:.5g} {unit} · '
                                        f'{dims.pitch / factor:.5g} {unit}/rev')
            if self.model_axis_selected() and self.controls['use_reference_diameter'].isChecked():
                _, linked_diameter = resolve_model_coil_axis(self.axis_spec(), self.source.results, self.source.body_names)
                diameter = linked_diameter + self.controls[COIL_REFERENCE_DIAMETER].value()
                self.dimensions.setText(self.dimensions.text() + f' · Ø{diameter / factor:.5g} {unit}')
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
            if self.show_preview.isChecked():
                self.preview = plotter.add_mesh(b123d_to_pro_mesh(show, .01, .1), name='coil_preview', color='#51b4de',
                                                opacity=.78, pickable=False, reset_camera=False, render=False)
                if self.parent_actor is not None and (
                        self.editing is not None or feature.parameters['operation'] != 'new_body'):
                    self.parent_actor.SetVisibility(False)
            self.candidate, self.result_shape = candidate, result
            self.message.clear()
        except (ValueError, RuntimeError) as exc:
            self.dimensions.clear()
            self.message.setText(self.translate(str(exc)))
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
        self.end_axis_pick()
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
