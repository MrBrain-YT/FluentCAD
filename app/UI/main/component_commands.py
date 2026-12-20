"""Commands that create flat-aligned components and transfer B-rep ownership."""

from PySide6 import QtCore, QtWidgets

from UI.model.component_graph import EXTERNAL_KIND, component_projection, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph


def _update_component_lock(owner, occurrence, value, update, status):
    manager = owner.action_manager
    if not owner._direct_model_allowed() or getattr(manager, 'active_component_occurrence', None) is not None:
        return False
    graph, part = manager.parametric_graph, manager.current_part
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    if graph is None or graph.latest_solid is not part:
        owner.report_status(tr('Choose an active component.'))
        return False
    try:
        candidate = update(graph, occurrence, value)
        if candidate is graph or manager.parametric_graph is not graph or manager.current_part is not part:
            return False
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    owner.report_status(tr(status))
    return True


def ground_child_command(owner, occurrence, enabled):
    from UI.model.component_ground import set_parent_ground

    return _update_component_lock(owner, occurrence, enabled, set_parent_ground,
                                  'Component fixed relative to its parent.' if enabled
                                  else 'Component released from its parent.')


def pin_component_command(owner, occurrence, pinned):
    from UI.model.component_pin import set_component_pin

    return _update_component_lock(owner, occurrence, pinned, set_component_pin,
                                  'Component pinned in its current pose.' if pinned else 'Component unpinned.')


def open_new_component(owner, *, parent=None):
    if not owner._direct_model_allowed():
        owner.report_status('Finish the active operation before creating a component.')
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    if graph is None and manager.current_part is not None:
        owner.report_status('Convert this solid to a parametric model before creating components.')
        return False
    baseline = graph if graph is not None else FeatureGraph()
    creations, _ = component_projection(baseline)
    documents = getattr(owner, 'documents', None)
    document = getattr(documents, 'current', None)
    original = graph.to_data() if graph is not None else None
    tr = getattr(getattr(owner, 'shell_language', None), 'text', str)
    title = 'New Child Component' if parent is not None else 'New Component'
    requested, accepted = owner.panel_inputs.getText(owner.window, tr(title), tr('Component name'),
                                                     text=f'Component {len(creations) + 1}')
    if (not accepted or owner.action_manager is not manager or manager.parametric_graph is not graph
            or getattr(documents, 'current', None) is not document or not owner._direct_model_allowed()
            or (graph is not None and graph.to_data() != original)):
        return False
    try:
        name = requested.strip()
        if parent is None:
            feature = Feature.create(f'New Component: {name}', 'component_create', new_component_parameters(name))
            candidate = baseline.inserting(len(baseline.features), (feature,))
        else:
            from UI.model.component_graph import prepare_child_component

            if manager.parametric_graph is not graph or graph is None:
                raise ValueError('Choose an active component.')
            candidate, _ = prepare_child_component(graph, parent, name)
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True,
                                         initial_undo=baseline if graph is None else None)
        owner.report_status(f'Created component {name}.')
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    return True


def move_bodies_to_component(owner, key=None):
    if not owner._direct_model_allowed():
        owner.report_status('Finish the active operation before transferring body ownership.')
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    if graph is None or manager.current_part is None or manager.current_part is not graph.latest_solid:
        owner.report_status('Select a parametric solid body first.')
        return False
    creations, owners = component_projection(graph)
    if not creations:
        owner.report_status('Create a component first.')
        return False
    selected = set(owner.model_browser.selected_object_keys())
    if key is not None and key not in selected:
        selected = {key}
    indices = sorted(index for kind, index in selected if kind == 'body')
    source = graph.latest_solid_id
    names = graph.body_names.get(source, ())
    if not indices or any(type(index) is not int or not 0 <= index < len(names)
                          or names[index] is None or names.count(names[index]) != 1 for index in indices):
        owner.report_status('Select bodies with unique parametric identities. Ambiguous bodies cannot be transferred.')
        return False
    body_ids = [names[index] for index in indices]
    from collections import Counter
    counts = Counter(record.definition.identity for record in creations.values())
    external_definitions = {record.definition.identity for key, record in creations.items()
                            if graph.feature_step(key).kind == EXTERNAL_KIND}
    if any(counts[owners.get(body)] > 1 or owners.get(body) in external_definitions for body in body_ids):
        owner.report_status('Linked components cannot transfer individual bodies in this Timeline position.')
        return False
    destinations = [('Root (unassigned bodies)', None, None)]
    destinations += [(f'{i}. {creation.definition.name}', feature_id, creation.definition.identity)
                     for i, (feature_id, creation) in enumerate(creations.items(), 1)
                     if counts[creation.definition.identity] == 1 and creation.definition.identity not in external_definitions]
    labels = [label for label, _, _ in destinations]
    label, accepted = owner.panel_inputs.getItem(owner.window, 'Move to Component',
        f'Ownership of {len(body_ids)} selected body/bodies (geometry stays in place)', labels, 0, False)
    if not accepted or graph is not manager.parametric_graph:
        return False
    _, dest, owner_id = destinations[labels.index(label)]
    if all(owners.get(identity) == owner_id for identity in body_ids):
        return False
    feature = Feature.create('Move to Component', 'component_assign',
                             {'body_ids': body_ids, 'destination': dest}, source)
    try:
        candidate = graph.inserting(len(graph.features), (feature,))
        if feature.id not in candidate.results:
            raise ValueError(candidate.blocked.get(feature.id, 'Component assignment is unavailable.'))
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
        owner.report_status(f'Moved {len(body_ids)} body/bodies to {label}. Geometry stays in place.')
    except (ValueError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, 'Move to Component', str(exc))
        return False
    return True


class TranslateComponentDialog(QtWidgets.QDialog):
    def __init__(self, name, units, world_origin, parent=None, *, preview, frame=None, contact=None,
                 translate=lambda text: text):
        super().__init__(parent)
        from UI.model.document_units import LENGTH_UNITS
        self.setObjectName('translateComponentPosition')
        self.preview = preview
        self.handles = None
        self.frame, self.contact = frame, contact
        self.local_axes = False
        self.displayed_offset = (0., 0., 0.)
        self.candidate = None
        self.result_shape = None
        self.prepare_candidate = None
        self._redraw = QtCore.QTimer(self, singleShot=True, interval=16)
        self._redraw.timeout.connect(self.refresh)
        self.tr_text = translate
        self.factor = LENGTH_UNITS[units]
        self.units, self.origin = units, world_origin
        self.setWindowTitle(translate('Translate Component'))
        layout = QtWidgets.QVBoxLayout(self)
        position = ', '.join(f'{value / self.factor:.8g}' for value in world_origin)
        label = QtWidgets.QLabel(name + '\n' + translate('Saved placement offset XYZ: ({position}) {unit}').format(
            position=position, unit=units))
        label.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(label)
        self.help_text = help_text = QtWidgets.QLabel(translate(
            'Enter offsets along the root axes. Preview does not change the saved model.'))
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        form = QtWidgets.QFormLayout()
        self.axes = QtWidgets.QComboBox()
        self.axes.setObjectName('componentPositionAxes')
        self.axes.addItem(translate('Root axes'), False)
        if frame is not None:
            self.axes.addItem(translate('Component axes'), True)
        form.addRow(translate('Axes'), self.axes)
        self.fields = []
        for axis in 'XYZ':
            field = QtWidgets.QDoubleSpinBox()
            field.setDecimals(6)
            field.setRange(-1e6 / self.factor, 1e6 / self.factor)
            field.setSuffix(' ' + units)
            field.setSingleStep(1)
            field.setKeyboardTracking(False)
            field.setObjectName('componentPosition' + axis)
            form.addRow(axis, field)
            self.fields.append(field)
        layout.addLayout(form)
        self.preview_position = QtWidgets.QLabel()
        self.preview_position.setObjectName('componentPositionPreview')
        self.preview_position.setTextFormat(QtCore.Qt.PlainText)
        self.preview_position.setWordWrap(True)
        layout.addWidget(self.preview_position)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.capture = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.capture.setText(translate('Capture Position'))
        self.revert = self.buttons.addButton(translate('Revert Position'), QtWidgets.QDialogButtonBox.ResetRole)
        self.revert.clicked.connect(self.revert_position)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        for field in self.fields:
            field.valueChanged.connect(self.request_preview)
        self.axes.currentIndexChanged.connect(self.change_axes)
        self.refresh()
        layout.addWidget(self.buttons)

    def entered_offsets(self):
        return tuple(field.value() * self.factor for field in self.fields)

    def offsets(self):
        from UI.model.component_placement import rotate_component_offset

        entered = self.entered_offsets()
        return rotate_component_offset(self.frame, entered) if self.local_axes else entered

    def change_axes(self, _index):
        from UI.model.component_placement import rotate_component_offset

        selected = self.axes.currentData()
        if selected is None or selected == self.local_axes:
            return
        self._redraw.stop()
        for field in self.fields:
            with QtCore.QSignalBlocker(field):
                field.interpretText()
        world = self.offsets()
        values = rotate_component_offset(self.frame, world, inverse=True) if selected else world
        values = tuple(value / self.factor for value in values)
        # A rotated combination may exceed a single input's range. Do not silently clamp.
        if any(not field.minimum() - 1.e-9 <= value <= field.maximum() + 1.e-9
               for field, value in zip(self.fields, values, strict=True)):
            with QtCore.QSignalBlocker(self.axes):
                self.axes.setCurrentIndex(self.axes.findData(self.local_axes))
            self.refresh()
            self.preview_position.setText(self.tr_text('The current offset is out of range in the selected axes.'))
            return
        self.local_axes = selected
        for field, value in zip(self.fields, values, strict=True):
            with QtCore.QSignalBlocker(field):
                field.setValue(value)
        if self.handles is not None:
            self.handles.update_translation_basis()
        self.refresh()

    def update_help(self):
        if self.handles is not None:
            text = 'Drag an arrow or plane in the view, or enter XYZ offsets. Capture to save the position.'
        elif self.local_axes:
            text = 'Enter offsets along the component axes. Preview does not change the saved model.'
        else:
            text = 'Enter offsets along the root axes. Preview does not change the saved model.'
        self.help_text.setText(self.tr_text(text))

    def mount_handles(self):
        from UI.main.component_position_preview import ComponentPositionHandles

        if not self.preview.current() or self.preview.source is None or not self.preview.source.GetVisibility():
            return
        self.handles = ComponentPositionHandles(self)
        self.update_help()
        self.refresh()

    def request_preview(self, *_):
        if self.handles is None:
            self.refresh()
        else:
            self.capture.setEnabled(False)
            if not self._redraw.isActive():
                self._redraw.start()

    def finish_move_drag(self):
        self._redraw.stop()
        self.refresh()

    def refresh(self):
        offset = self.offsets()
        requested_move = any(abs(value) > 1.e-8 for value in offset)
        self.revert.setEnabled(requested_move)
        self.update_help()
        actual, blocked = offset, False
        try:
            if self.contact is not None and requested_move and self.preview.current():
                motion = self.contact.resolve(offset)
                actual, blocked = motion.displacement, motion.blocker is not None
            self.displayed_offset = actual
            available = self.preview.update(actual, render=self.handles is None)
        except (ValueError, RuntimeError) as exc:
            self.preview.restore()
            self.preview_position.setText(str(exc))
            available = False
        else:
            if not available:
                self.preview_position.setText(self.tr_text(
                    'Show the component in the current model to preview its position.'))
            else:
                def label(value):
                    scaled = value / self.factor
                    return f'{(0. if abs(scaled) < 1.e-10 else scaled):.8g}'

                position = ', '.join(label(value + delta)
                                     for value, delta in zip(self.origin, actual, strict=True))
                label_text = ('Position limited by contact XYZ: ({position}) {unit}' if blocked
                              else 'Preview placement offset XYZ: ({position}) {unit}')
                self.preview_position.setText(self.tr_text(label_text).format(position=position, unit=self.units))
        self.capture.setEnabled(available and any(abs(value) > 1.e-8 for value in actual))
        if self.handles is not None and available:
            self.handles.sync()

    def revert_position(self):
        self._redraw.stop()
        for field in self.fields:
            with QtCore.QSignalBlocker(field):
                field.setValue(0.)
        self.refresh()

    def accept(self):
        for field in self.fields:
            field.interpretText()
        self.finish_move_drag()
        if self.capture.isEnabled():
            if self.prepare_candidate is not None:
                try:
                    self.candidate = self.prepare_candidate(self.entered_offsets(), self.local_axes)
                except (ValueError, RuntimeError) as exc:
                    self.preview_position.setText(str(exc))
                    return
                self.result_shape = self.candidate.latest_solid
            super().accept()

    def done(self, result):
        self._redraw.stop()
        try:
            if self.handles is not None:
                self.handles.close()
        finally:
            self.handles = None
            self.preview.restore()
            super().done(result)


def translate_component(owner, occurrence):
    from UI.model.component_contact import contact_plan
    from UI.model.component_placement import PLACEMENT_KIND, placement_world_transform, prepare_placement
    from UI.main.component_position_preview import ComponentPositionPreview

    if not owner._direct_model_allowed():
        owner.report_status('Finish the active operation before translating a component.')
        return False
    manager = owner.action_manager
    if manager.active_component_occurrence is not None:
        owner.report_status('Activate the root to translate an independent component.')
        return False
    graph = manager.parametric_graph
    if graph is None or manager.current_part is None or manager.current_part is not graph.latest_solid:
        owner.report_status('Open an active solid component first.')
        return False
    records, _ = component_projection(graph)
    creation_id = next((identity for identity, result in records.items() if result.occurrence.identity == occurrence), None)
    if creation_id is None:
        return False
    try:
        source, prepared = prepare_placement(graph, creation_id, (1., 0., 0.), use_contact=False)
        _, frame = placement_world_transform(graph.features, graph.results, source, occurrence)
        origin = tuple(frame.position)
        contact = contact_plan(graph.features, graph.results, graph.latest_solid, graph.body_names[source], creation_id)
    except ValueError as exc:
        owner.report_status(str(exc))
        return False
    indices = tuple(index for index, name in enumerate(graph.body_names[source]) if name in prepared['members'])
    preview = ComponentPositionPreview(manager, graph, indices)
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    dialog = TranslateComponentDialog(records[creation_id].definition.name, manager.document_units,
                                      origin, owner.window, preview=preview, frame=frame, contact=contact, translate=tr)

    def candidate_for(offsets, local):
        if not preview.current():
            raise ValueError('The model changed. Reopen Translate Component.')
        source, args = prepare_placement(graph, creation_id, offsets, local=local)
        feature = Feature.create('Capture Position', PLACEMENT_KIND, args, source)
        candidate = graph.inserting(len(graph.features), (feature,))
        if feature.id not in candidate.results:
            raise ValueError(candidate.blocked.get(feature.id, 'The component placement is unavailable.'))
        return candidate

    if getattr(owner, 'operation_content', None) is not None:
        dialog.prepare_candidate = candidate_for
        owner.show_scene_operation(dialog, dialog.windowTitle())
        try:
            dialog.mount_handles()
        except (ValueError, RuntimeError) as exc:
            owner.report_status(str(exc))
        return True

    try:
        accepted = dialog.exec() == QtWidgets.QDialog.Accepted
        offsets, local = dialog.entered_offsets(), dialog.local_axes
    finally:
        preview.restore()
        dialog.deleteLater()
    if not accepted or not preview.current():
        return False
    try:
        candidate = candidate_for(offsets, local)
        manager.install_parametric_graph(candidate, preserve_camera=True)
        owner.report_status(tr('Translated {name} along the selected axes.').format(
            name=records[creation_id].definition.name))
    except (ValueError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, 'Translate Component', str(exc))
        return False
    return True


class DuplicateComponentDialog(QtWidgets.QDialog):
    def __init__(self, original_name, units, gap, parent=None):
        super().__init__(parent)
        from UI.model.document_units import LENGTH_UNITS
        self.factor = LENGTH_UNITS[units]
        self.setWindowTitle('Duplicate as New Component')
        layout = QtWidgets.QVBoxLayout(self)
        hint = QtWidgets.QLabel(
            'Creates independent copies of the owned solid bodies. Source changes will not update the copy.')
        hint.setWordWrap(True)
        layout.addWidget(hint)
        form = QtWidgets.QFormLayout()
        self.name = QtWidgets.QLineEdit(f'{original_name[:75]} copy')
        self.name.setMaxLength(80)
        self.name.selectAll()
        form.addRow('New component name', self.name)
        self.fields = []
        for axis, initial in zip('XYZ', (gap, 0., 0.), strict=True):
            field = QtWidgets.QDoubleSpinBox()
            field.setDecimals(6)
            field.setRange(-1.e6 / self.factor, 1.e6 / self.factor)
            field.setValue(initial / self.factor)
            field.setSuffix(' ' + units)
            form.addRow(f'Root {axis} offset', field)
            self.fields.append(field)
        layout.addLayout(form)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.name.textChanged.connect(self.refresh)
        for field in self.fields:
            field.valueChanged.connect(self.refresh)
        self.refresh()
        layout.addWidget(self.buttons)

    def offset(self):
        return tuple(field.value() * self.factor for field in self.fields)

    def refresh(self):
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(
            bool(self.name.text().strip()) and any(abs(value) > 1.e-8 for value in self.offset()))


def duplicate_component(owner, occurrence):
    from UI.model.component_paste import duplicate_as_new, source_component_bodies, suggested_offset

    if not owner._direct_model_allowed():
        owner.report_status('Finish the active operation before duplicating a component.')
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    if graph is None or manager.current_part is None or manager.current_part is not graph.latest_solid:
        owner.report_status('Open an active solid component first.')
        return False
    try:
        source, bodies = source_component_bodies(graph, occurrence)
        gap = suggested_offset(bodies)
    except ValueError as exc:
        owner.report_status(str(exc))
        return False
    dialog = DuplicateComponentDialog(source.definition.name, manager.document_units, gap, owner.window)
    if dialog.exec() != QtWidgets.QDialog.Accepted or manager.parametric_graph is not graph:
        return False
    try:
        candidate, _ = duplicate_as_new(graph, occurrence, dialog.name.text(), dialog.offset())
        manager.install_parametric_graph(candidate, preserve_camera=True)
        # Keep the view direction, but fit the expanded aggregate so an
        # offset copy is not silently left outside the active viewport.
        manager.plotter.reset_camera()
        owner.report_status(f'Created independent component {dialog.name.text().strip()}.')
    except (ValueError, RuntimeError, OSError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, 'Duplicate as New Component', str(exc))
        return False
    return True
