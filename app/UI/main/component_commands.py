"""Commands that create flat-aligned components and transfer B-rep ownership."""

from PySide6 import QtCore, QtWidgets

from UI.model.component_graph import EXTERNAL_KIND, component_projection, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph


def open_new_component(owner):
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
    requested, accepted = owner.panel_inputs.getText(owner.window, 'New Component', 'Component name',
                                                     text=f'Component {len(creations) + 1}')
    if not accepted:
        return False
    try:
        name = requested.strip()
        feature = Feature.create(f'New Component: {name}', 'component_create', new_component_parameters(name))
        candidate = baseline.inserting(len(baseline.features), (feature,))
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
        if graph is None:
            manager.graph_undo.append(baseline.to_data())
        owner.report_status(f'Created component {name}.')
    except (ValueError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, 'New Component', str(exc))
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
    def __init__(self, name, units, world_origin, parent=None):
        super().__init__(parent)
        from UI.model.document_units import LENGTH_UNITS
        self.factor = LENGTH_UNITS[units]
        self.setWindowTitle('Translate Component')
        layout = QtWidgets.QVBoxLayout(self)
        position = ', '.join(f'{value / self.factor:.8g}' for value in world_origin)
        label = QtWidgets.QLabel(f'{name}\nCurrent root XYZ: ({position}) {units}')
        label.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(label)
        help_text = QtWidgets.QLabel('Enter relative offsets along the root axes. Only owned solid bodies move.')
        help_text.setWordWrap(True)
        layout.addWidget(help_text)
        form = QtWidgets.QFormLayout()
        self.fields = []
        for axis in 'XYZ':
            field = QtWidgets.QDoubleSpinBox()
            field.setDecimals(6)
            field.setRange(-1e6 / self.factor, 1e6 / self.factor)
            field.setSuffix(' ' + units)
            field.setSingleStep(1)
            form.addRow(axis, field)
            self.fields.append(field)
        layout.addLayout(form)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        for field in self.fields:
            field.valueChanged.connect(self.refresh)
        self.refresh()
        layout.addWidget(self.buttons)

    def offsets(self):
        return tuple(field.value() * self.factor for field in self.fields)

    def refresh(self):
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(any(abs(value) > 1.e-8 for value in self.offsets()))


def translate_component(owner, occurrence):
    from UI.model.component_placement import PLACEMENT_KIND, placement_pose, prepare_placement

    if not owner._direct_model_allowed():
        owner.report_status('Finish the active operation before translating a component.')
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    if graph is None or manager.current_part is None or manager.current_part is not graph.latest_solid:
        owner.report_status('Open an active solid component first.')
        return False
    records, _ = component_projection(graph)
    creation_id = next((identity for identity, result in records.items() if result.occurrence.identity == occurrence), None)
    if creation_id is None:
        return False
    try:
        source, _ = prepare_placement(graph, creation_id, (1., 0., 0.))
        _, origin = placement_pose(graph.features, graph.results, source, occurrence)
    except ValueError as exc:
        owner.report_status(str(exc))
        return False
    dialog = TranslateComponentDialog(records[creation_id].definition.name, manager.document_units,
                                      origin, owner.window)
    if dialog.exec() != QtWidgets.QDialog.Accepted or manager.parametric_graph is not graph:
        return False
    try:
        source, args = prepare_placement(graph, creation_id, dialog.offsets())
        feature = Feature.create('Translate Component', PLACEMENT_KIND, args, source)
        candidate = graph.inserting(len(graph.features), (feature,))
        if feature.id not in candidate.results:
            raise ValueError(candidate.blocked.get(feature.id, 'The component placement is unavailable.'))
        manager.install_parametric_graph(candidate, preserve_camera=True)
        owner.report_status(f'Translated {records[creation_id].definition.name} along root axes.')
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
