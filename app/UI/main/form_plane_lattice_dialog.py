"""Insert and review a certified local three-sequence Form lattice."""

from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.main.form_display_shortcuts import FormDisplayShortcuts
from UI.main.form_lattice_preview import FormLatticePreview
from UI.main.form_lattice_pole_picker import FormLatticePolePicker
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import Feature
from UI.model.form_plane import FORM_PLANE_KIND, FormPlaneProjectionError, form_chart
from UI.model.form_plane_local_lattice import (
    FORM_PLANE_LOCAL_LATTICE, coarse_form_lattice_sequences, insert_form_local_lattice,
    extend_form_local_lattice, remaining_lattice_columns, extend_lattice_sequence, remaining_lattice_sequences,
    lattice_records, move_form_lattice_poles, reduce_form_lattice_movement, supports_form_local_lattice,
)
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND


FORM_LATTICE_TITLE = 'Local Form Lattice…'


class FormPlaneLatticeDialog(QtWidgets.QDialog):
    def __init__(self, owner, initial, current, review, clear_preview, show_mode, *, frame=None, can_finish_surface=False, prepare_finish=None, show_input_controls=None):
        super().__init__(owner.window)
        self.tr_text = getattr(getattr(owner, 'shell_language', None), 'text', str)
        self.initial, self.current, self.review = deepcopy(initial), current, review
        self.clear_preview, self.frame = clear_preview, frame
        self.show_input_controls = show_input_controls
        self.input_controls_only = False
        self.failed_motion = self.pending_reduction = None
        self.reduced_preview = False
        self.approved = self.candidate = self.motion_base = None
        self.can_finish_surface = can_finish_surface
        self.prepare_finish = prepare_finish
        self.finish_candidate = self.finish_origin = None
        self.approved_surface = self.candidate_changed = False
        self.unit = owner.action_manager.document_units
        self.scale = LENGTH_UNITS[self.unit]
        self.setObjectName('formPlaneLatticeTool')
        tr = self.tr_text
        self.setWindowTitle(tr(FORM_LATTICE_TITLE))
        layout = QtWidgets.QVBoxLayout(self)
        note = QtWidgets.QLabel(tr('Refine original U rows and V columns. Insertion alone does not move the surface.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        form = QtWidgets.QFormLayout()
        layout.addLayout(form)
        self.display = QtWidgets.QComboBox()
        self.display.setObjectName('formLatticeDisplay')
        for mode, label in (('cage', 'Box Display'), ('frame', 'Control Frame Display'), ('smooth', 'Smooth Display')):
            self.display.addItem(tr(label), mode)
        self.display.setCurrentIndex(2)
        self.display.currentIndexChanged.connect(lambda: self.change_display(show_mode))
        form.addRow(tr('Display Mode'), self.display)
        cage_note = QtWidgets.QLabel(tr('The cage shows the original grid and its local control sequences, not the derived tensor net.'))
        cage_note.setWordWrap(True)
        layout.addWidget(cage_note)
        self.status = QtWidgets.QLabel()
        self.status.setObjectName('formLatticeStatus')
        self.status.setTextFormat(QtCore.Qt.PlainText)
        self.status.setWordWrap(True)
        self.selectors, self.stations = {}, {}
        saved = self.initial.get(FORM_PLANE_LOCAL_LATTICE)
        if saved is not None:
            rows, columns = (), remaining_lattice_columns(self.initial)
            records = (*saved['rows'], saved['column'])
            allow_second = 'second_column' in saved or bool(columns)
        else:
            rows, columns = coarse_form_lattice_sequences(self.initial)
            records = (None, None, None)
            chart = form_chart(self.initial)
            allow_second = len(columns) >= 2 and len(chart.v_knots) - 7 <= 6
        keys = ('firstRow', 'secondRow', 'column')
        titles = ('First original U row', 'Second original U row', 'Original V column')
        pools = (rows, rows, columns)
        examples = (31., 76., 52.)
        if allow_second:
            keys += ('secondColumn',)
            titles += ('Optional second V column',)
            pools += (columns,)
            records += (saved.get('second_column') if saved is not None else None,)
            examples += (81.,)
        self.additional = {}
        self.sequence_titles = {'first_row': tr(titles[0]), 'second_row': tr(titles[1]), 'column': tr(titles[2])}
        if allow_second:
            self.sequence_titles['second_column'] = tr(titles[3])
        if saved is not None:
            for axis, prefix, record_key, default in (('U', 'row', 'extra_rows', 43.), ('V', 'column', 'extra_columns', 24.)):
                for number, record in enumerate(saved.get(record_key, ()), 3):
                    name = f'{prefix}_{number}'
                    label = tr('Original U row {number}' if axis == 'U' else 'Original V column {number}').format(number=number)
                    self.sequence_titles[name] = label
                    keys += (name,)
                    titles += (label,)
                    pools += ((),)
                    records += (record,)
                    examples += (default,)
                if axis == 'V' and 'second_column' not in saved:
                    continue
                choices = remaining_lattice_sequences(self.initial, axis)
                if choices:
                    number = len(saved.get(record_key, ())) + 3
                    name = f'{prefix}_{number}'
                    label = tr('Original U row {number}' if axis == 'U' else 'Original V column {number}').format(number=number)
                    keys += (name,)
                    titles += (label,)
                    pools += (choices,)
                    records += (None,)
                    examples += (default,)
                    self.additional[name] = axis
                    self.sequence_titles[name] = label
        for key, title, pool, record, initial_station in zip(keys, titles, pools, records, examples, strict=True):
            picker = QtWidgets.QComboBox()
            picker.setObjectName('formLattice_' + key)
            if record is None:
                picker.addItem(tr('Select…'), None)
                for index in pool:
                    picker.addItem(str(index + 1), index)
            else:
                picker.addItem(str(record['index'] + 1), record['index'])
                picker.setEnabled(False)
            form.addRow(tr(title), picker)
            station = QtWidgets.QDoubleSpinBox()
            station.setObjectName('formLatticeStation_' + key)
            station.setRange(.01, 99.99)
            station.setDecimals(3)
            station.setValue(initial_station if record is None else 100. * record['at'])
            station.setSuffix(' %')
            station.setEnabled(record is None)
            form.addRow(tr('Knot station'), station)
            self.selectors[key], self.stations[key] = picker, station
        self.verify_button = QtWidgets.QPushButton(tr('Review Local Lattice'))
        self.verify_button.setObjectName('formLatticeReview')
        self.verify_button.setAutoDefault(False)
        layout.addWidget(self.verify_button)
        self.motion = QtWidgets.QGroupBox(tr('Local pole displacement'))
        self.motion.setObjectName('formLatticeMotion')
        moves = QtWidgets.QFormLayout(self.motion)
        instructions = QtWidgets.QLabel(tr('Choose up to one pole per sequence. Review all displacements together in the local XYZ frame.'))
        instructions.setWordWrap(True)
        moves.addRow(instructions)
        self.poles, self.vectors, self.pick_buttons = {}, {}, {}
        self.pole_picker = None
        labels = self.sequence_titles.items()
        self.motion_rows = {}
        for key, title in labels:
            row = QtWidgets.QWidget()
            row_layout = QtWidgets.QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            picker = QtWidgets.QComboBox()
            picker.setObjectName('formLatticePole_' + key)
            row_layout.addWidget(picker)
            pick = QtWidgets.QPushButton(tr('Pick Pole in Viewport'))
            pick.setObjectName('formLatticePick_' + key)
            pick.setAccessibleName(f'{tr(title)}: {tr("Pick Pole in Viewport")}')
            pick.setAutoDefault(False)
            row_layout.addWidget(pick)
            self.pick_buttons[key] = pick
            fields = []
            for axis in 'XYZ':
                field = QtWidgets.QDoubleSpinBox()
                field.setObjectName(f'formLatticeDelta_{key}_{axis}')
                field.setAccessibleName(f'{tr(title)}: {axis}')
                field.setRange(-100000. / self.scale, 100000. / self.scale)
                field.setDecimals(5)
                field.setKeyboardTracking(False)
                field.setPrefix(axis + ' ')
                field.setSuffix(' ' + self.unit)
                row_layout.addWidget(field)
                field.valueChanged.connect(self.invalidate_movement)
                field.lineEdit().textEdited.connect(self.invalidate_movement)
                fields.append(field)
            self.poles[key], self.vectors[key] = picker, tuple(fields)
            picker.currentIndexChanged.connect(self.invalidate_movement)
            moves.addRow(tr(title), row)
            self.motion_rows[key] = row
        self.review_motion_button = QtWidgets.QPushButton(tr('Review Pole Displacements'))
        self.review_motion_button.setObjectName('formLatticeReviewMotion')
        self.review_motion_button.setAutoDefault(False)
        self.review_motion_button.clicked.connect(self.verify_movement)
        moves.addRow(self.review_motion_button)
        self.reduce_button = QtWidgets.QPushButton(tr('Review Shorter Displacements'))
        self.reduce_button.setObjectName('formLatticeReviewShorter')
        self.reduce_button.setAutoDefault(False)
        self.reduce_button.clicked.connect(self.review_shorter)
        moves.addRow(self.reduce_button)
        self.use_shorter_button = QtWidgets.QPushButton(tr('Use Shorter Displacements'))
        self.use_shorter_button.setObjectName('formLatticeUseShorter')
        self.use_shorter_button.setAutoDefault(False)
        self.use_shorter_button.clicked.connect(self.use_shorter)
        moves.addRow(self.use_shorter_button)
        layout.addWidget(self.motion)
        layout.addWidget(self.status)
        self.finish_surface = QtWidgets.QCheckBox(tr('Create a linked surface when finishing'))
        self.finish_surface.setObjectName('formLatticeFinishSurface')
        self.finish_surface.setToolTip(tr('Keep the editable Form in history and show its exact linked surface.'))
        self.finish_surface.setVisible(can_finish_surface)
        self.finish_surface.toggled.connect(self.sync_accept)
        layout.addWidget(self.finish_surface)
        self.finish_status = QtWidgets.QLabel()
        self.finish_status.setObjectName('formLatticeFinishStatus')
        self.finish_status.setWordWrap(True)
        self.finish_status.setTextFormat(QtCore.Qt.PlainText)
        self.finish_status.hide()
        layout.addWidget(self.finish_status)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.accept_button = buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.accept_button.setText(tr('Save Local Lattice'))
        self.accept_button.setAutoDefault(False)
        buttons.accepted.connect(self.confirm)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.verify_button.clicked.connect(self.verify)
        for picker in self.selectors.values():
            picker.currentIndexChanged.connect(self.invalidate)
        for station in self.stations.values():
            station.valueChanged.connect(self.invalidate)
            station.lineEdit().textEdited.connect(self.invalidate)
        self.invalidate()

    def change_display(self, show_mode):
        if self.reduced_preview or self.failed_motion is not None:
            self.invalidate_movement()
        show_mode(self.display.currentData())

    def sync_picker(self):
        if self.pole_picker is not None:
            self.pole_picker.sync()

    def clear_candidate(self, *, keep_input_controls=False):
        if (self.candidate is not None or self.pending_reduction is not None
                or (self.input_controls_only and not keep_input_controls)):
            self.clear_preview()
            self.input_controls_only = False
        self.candidate = self.failed_motion = self.pending_reduction = None
        self.candidate_changed = False
        self.finish_candidate = self.finish_origin = None
        self.finish_status.clear()
        self.finish_status.hide()
        self.reduced_preview = False
        self.reduce_button.hide()
        self.use_shorter_button.hide()
        self.accept_button.setEnabled(False)
        self.sync_picker()

    def invalidate(self, *_):
        self.clear_candidate()
        self.motion_base = None
        self.motion.hide()
        self.status.setText(self.tr_text('Select the original sequences and review the local lattice.'))

    def update_motion_controls(self):
        for key, fields in self.vectors.items():
            enable = self.poles[key].currentData() is not None
            for field in fields:
                field.setEnabled(enable)
        self.review_motion_button.setEnabled(self.motion_base is not None)

    def set_motion_base(self, draft):
        self.motion_base = draft
        spec = draft[FORM_PLANE_LOCAL_LATTICE]
        records = lattice_records(spec)
        for key, picker in self.poles.items():
            record = records.get(key)
            self.motion.layout().setRowVisible(self.motion_rows[key], record is not None)
            with QtCore.QSignalBlocker(picker):
                picker.clear()
                picker.addItem(self.tr_text('Do not move'), None)
                for index in range(len(record['offsets_xyz']) if record is not None else 0):
                    picker.addItem(self.tr_text('Pole {number}').format(number=index + 1), index)
            for field in self.vectors[key]:
                with QtCore.QSignalBlocker(field):
                    field.setValue(0.)
        self.update_motion_controls()
        self.motion.show()
        self.sync_picker()

    def restore_input_controls(self):
        # The verified input is intentionally separate from an approved
        # candidate. A changed vector invalidates only the proposed output;
        # the remaining original poles must still be selectable.
        if (not self.input_controls_only and self.motion_base is not None
                and self.current() and self.show_input_controls is not None):
            try:
                self.show_input_controls(self.motion_base, self.display.currentData())
                self.input_controls_only = True
            except (ValueError, RuntimeError):
                self.clear_preview()
            self.sync_picker()

    def invalidate_movement(self, *_):
        self.clear_candidate(keep_input_controls=True)
        self.restore_input_controls()
        self.update_motion_controls()
        self.status.setText(self.tr_text('Review the changed pole displacements before saving.'))

    def verify(self):
        for field in self.stations.values():
            field.interpretText()
        self.invalidate()
        try:
            if not self.current():
                raise ValueError('The Form Plane changed. Reopen the local lattice editor.')
            if FORM_PLANE_LOCAL_LATTICE in self.initial:
                draft = self.initial
                optional = self.selectors.get('secondColumn')
                if (optional is not None and optional.currentData() is not None
                        and 'second_column' not in self.initial[FORM_PLANE_LOCAL_LATTICE]):
                    draft = extend_form_local_lattice(self.initial, optional.currentData(),
                                                       self.stations['secondColumn'].value() / 100.)
                for name, axis in self.additional.items():
                    index = self.selectors[name].currentData()
                    if index is not None:
                        draft = extend_lattice_sequence(draft, axis, index, self.stations[name].value() / 100.)
            else:
                selected = {key: picker.currentData() for key, picker in self.selectors.items()}
                if any(selected[key] is None for key in ('firstRow', 'secondRow', 'column')):
                    raise ValueError('Select the original sequences and review the local lattice.')
                station = {key: field.value() / 100. for key, field in self.stations.items()}
                draft = insert_form_local_lattice(self.initial, rows=(
                    (selected['firstRow'], station['firstRow']),
                    (selected['secondRow'], station['secondRow']),
                ), column=selected['column'], v_at=station['column'],
                    second_column=(selected['secondColumn'], station['secondColumn'])
                    if selected.get('secondColumn') is not None else None)
            chart = form_chart(draft)
            self.candidate = self.review(draft, self.display.currentData())
        except (ValueError, RuntimeError) as error:
            self.status.setText(self.tr_text(str(error)))
            return
        self.set_motion_base(draft)
        text = self.tr_text('Verified local lattice: {u} U spans and {v} V spans. The original sequences remain editable.')
        self.status.setText(text.format(u=len(chart.u_knots) - 7, v=len(chart.v_knots) - 7))
        self.candidate_changed = draft != self.initial
        self.sync_accept()

    def verify_movement(self):
        for fields in self.vectors.values():
            for field in fields:
                field.interpretText()
        self.clear_candidate()
        try:
            if self.motion_base is None or not self.current():
                raise ValueError('The Form Plane changed. Reopen the local lattice editor.')
            requested = []
            for key, picker in self.poles.items():
                index = picker.currentData()
                if index is None:
                    continue
                xyz = tuple(field.value() * self.scale for field in self.vectors[key])
                if any(xyz):
                    requested.append((key, index, xyz))
            try:
                draft = move_form_lattice_poles(self.motion_base, requested) if requested else self.motion_base
            except FormPlaneProjectionError as error:
                self.failed_motion = tuple(requested)
                self.restore_input_controls()
                self.reduce_button.show()
                self.status.setText(self.tr_text(str(error)))
                return
            self.candidate = self.review(draft, self.display.currentData())
        except (ValueError, RuntimeError) as error:
            self.status.setText(self.tr_text(str(error)))
            return
        text = ('Verified all {count} local pole displacements together.' if requested
                else 'Reviewed the lattice without additional pole movement.')
        self.status.setText(self.tr_text(text).format(count=len(requested)))
        self.candidate_changed = draft != self.initial
        self.sync_accept()
        self.sync_picker()

    def review_shorter(self):
        requested = self.failed_motion
        if requested is None:
            return
        self.clear_candidate()
        try:
            if self.motion_base is None or not self.current():
                raise ValueError('The Form Plane changed. Reopen the local lattice editor.')
            reduced = reduce_form_lattice_movement(self.motion_base, requested, plane=self.frame)
            self.pending_reduction = self.review(reduced.proposal, self.display.currentData())
        except (ValueError, RuntimeError) as error:
            self.status.setText(self.tr_text(str(error)))
            return
        self.reduced_preview = True
        self.use_shorter_button.show()
        labels = self.sequence_titles
        actual = []
        for key, index, vector in requested:
            components = ', '.join(f'{axis} {delta * reduced.fraction / self.scale:.5f}'
                                   for axis, delta in zip('XYZ', vector, strict=True))
            pole = self.tr_text('Pole {number}').format(number=index + 1)
            actual.append(f'{labels[key]}, {pole}: {components} {self.unit}')
        title = self.tr_text('Shorter preview: {percent:.2f}% of each requested displacement.')
        self.status.setText(title.format(percent=100. * reduced.fraction) + '\n' + '\n'.join(actual))
        self.sync_picker()

    def use_shorter(self):
        if self.pending_reduction is None:
            return
        if not self.current():
            self.invalidate()
            self.status.setText(self.tr_text('The Form Plane changed. Reopen the local lattice editor.'))
            return
        self.candidate = self.pending_reduction
        self.pending_reduction = None
        self.use_shorter_button.hide()
        self.candidate_changed = True
        self.sync_accept()

    def sync_accept(self, *_):
        add_surface = self.can_finish_surface and self.finish_surface.isChecked()
        self.accept_button.setText(self.tr_text('Finish Form as Surface' if add_surface else 'Save Local Lattice'))
        self.finish_status.setVisible(add_surface and self.candidate is not None)
        ready = self.candidate is not None and (self.candidate_changed or add_surface)
        if add_surface and ready:
            if self.finish_origin is not self.candidate:
                self.finish_candidate = self.finish_origin = None
                try:
                    if not self.current() or self.prepare_finish is None:
                        raise ValueError('The Form Plane changed. Reopen the local lattice editor.')
                    self.finish_candidate = self.prepare_finish(self.candidate)
                except (ValueError, RuntimeError) as error:
                    self.finish_status.setText(self.tr_text(str(error)))
                else:
                    self.finish_origin = self.candidate
                    self.finish_status.setText(self.tr_text('Verified the actual linked surface before finishing.'))
            ready = self.finish_candidate is not None
        self.accept_button.setEnabled(ready)

    def confirm(self):
        if not self.current():
            self.invalidate()
            self.status.setText(self.tr_text('The Form Plane changed. Reopen the local lattice editor.'))
            return
        if self.candidate is None or not self.accept_button.isEnabled():
            return
        self.approved_surface = self.can_finish_surface and self.finish_surface.isChecked()
        self.approved = self.finish_candidate if self.approved_surface else self.candidate
        if self.approved is not None:
            self.accept()


def open_form_plane_lattice(owner, *, edit_id):
    manager = owner.action_manager
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    if not owner._direct_model_allowed() or manager.active_component_occurrence is not None:
        return False
    graph = manager.parametric_graph
    step = graph.feature_step(edit_id) if graph is not None else None
    if (step is None or step.kind != FORM_PLANE_KIND or step.suppressed or step.id not in graph.results
            or not supports_form_local_lattice(step.parameters)):
        owner.report_status(tr('Choose an editable Form Plane with room for two local U rows and a V column.'))
        return False
    baseline = owner._model_edit_baseline(manager, graph)
    plotter = manager.plotter
    scene = getattr(owner, 'surface_body_scene', None)
    units = manager.document_units
    outputs = {item.id for item in graph.features if item.kind == FORM_PLANE_OUTPUT_KIND and item.input_id == step.id}
    preview = FormLatticePreview(plotter, uuid4().hex)
    frame = graph.results.get(step.input_id) if step.input_id is not None else None
    hidden = {}

    def current():
        return (baseline() and manager.document_units == units
                and manager.active_component_occurrence is None and manager.plotter is plotter
                and getattr(owner, 'surface_body_scene', None) is scene)

    def restore_sources():
        if scene is not None:
            visible = {key for key, _, shown in scene.visible_rows() if shown}
            for key, actor in hidden.items():
                if key in visible and scene.actors.get(key) is actor:
                    actor.SetVisibility(True)
        hidden.clear()

    def hide_sources():
        if scene is not None:
            for key in (step.id, *outputs):
                original = scene.actors.get(key)
                if original is not None and original.GetVisibility():
                    hidden[key] = original
                    original.SetVisibility(False)

    def restore():
        preview.reset()
        restore_sources()
        manager.refresh_camera_clipping()

    def review(draft, display):
        candidate = graph.replacing(replace(step, parameters=draft)) if draft != step.parameters else graph
        if (step.id not in candidate.results or candidate.blocked.keys() - graph.blocked.keys()
                or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                       for key, issues in candidate.link_issues.items())):
            raise ValueError('The local lattice would leave a dependent feature unresolved.')
        preview.show(candidate.results[step.id].face, draft, frame, display)
        hide_sources()
        manager.refresh_camera_clipping()
        plotter.render()
        return candidate

    def clear_preview():
        restore()
        plotter.render()

    pole_picker = None

    def show_input_controls(draft, mode):
        if not current():
            raise ValueError('The Form Plane changed. Reopen the local lattice editor.')
        preview.show_controls(draft, frame, mode)
        if mode == 'cage':
            hide_sources()
        else:
            restore_sources()
        manager.refresh_camera_clipping()
        plotter.render()

    def show_mode(mode):
        if current():
            preview.set_mode(mode)
            if preview.pole_sites and 'surface' not in preview.actors:
                if mode == 'cage':
                    hide_sources()
                else:
                    restore_sources()
            manager.refresh_camera_clipping()
            if pole_picker is not None:
                pole_picker.sync()
            plotter.render()

    def prepare_finish(candidate):
        from UI.model.form_body_preflight import inspect_form_body

        if outputs or not current():
            raise ValueError('This Form already has a linked surface.' if outputs else
                             'The Form Plane changed. Reopen the local lattice editor.')
        original = inspect_form_body(candidate, step.id)
        if not original.passed:
            raise ValueError(original.issue.message)
        result = Feature.create(tr('Surface from {name}').format(name=step.name), FORM_PLANE_OUTPUT_KIND, {}, step.id)
        finished = candidate.inserting(len(candidate.features), [result])
        if (result.id not in finished.results or finished.blocked.keys() - graph.blocked.keys()
                or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                       for key, issues in finished.link_issues.items())):
            raise ValueError('The linked surface could not be created.')
        checked = inspect_form_body(finished, result.id)
        if not checked.passed:
            raise ValueError(checked.issue.message)
        return finished

    dialog = FormPlaneLatticeDialog(owner, step.parameters, current, review, clear_preview, show_mode,
                                     frame=frame, can_finish_surface=not outputs, prepare_finish=prepare_finish,
                                     show_input_controls=show_input_controls)
    pole_picker = dialog.pole_picker = FormLatticePolePicker(owner, dialog, preview)
    keys = FormDisplayShortcuts(owner, dialog, dialog.display.setCurrentIndex)
    try:
        if FORM_PLANE_LOCAL_LATTICE in step.parameters:
            dialog.verify()
        accepted = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
    finally:
        keys.close()
        pole_picker.close()
        restore()
        plotter.render()
        dialog.deleteLater()
    if not accepted or dialog.approved is None or not current() or not owner._direct_model_allowed():
        return False
    candidate = dialog.approved
    if candidate is graph:
        return False
    if manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True) is False:
        return False
    owner.report_status(tr('Linked surface created. The Form remains editable in history.'
                           if dialog.approved_surface else 'Local Form lattice saved.'))
    return True
