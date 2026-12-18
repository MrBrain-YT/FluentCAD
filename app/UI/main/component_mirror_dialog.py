"""Hosted controls for an associative, independent mirrored component."""

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.component_graph import component_occurrence_projection
from UI.model.component_mirror import prepare_component_mirror
from UI.model.document_units import LENGTH_UNITS


class ComponentMirrorDialog(QtWidgets.QDialog):
    def __init__(self, source_name, units, planes, parent=None, *, translate=None):
        super().__init__(parent)
        tr = translate or (lambda text: text)
        self.setObjectName('componentMirror')
        self.setWindowTitle(tr('Mirror Component'))
        self.factor = LENGTH_UNITS[units]
        layout = QtWidgets.QVBoxLayout(self)
        source = QtWidgets.QLabel(source_name)
        source.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(source)
        hint = QtWidgets.QLabel(tr('The mirror makes a separate component and rebuilds when the source geometry changes.'))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        form = QtWidgets.QFormLayout()
        self.name = QtWidgets.QLineEdit(tr('{name} (mirrored)').format(name=source_name[:63]))
        self.name.setObjectName('mirrorComponentName')
        self.name.setMaxLength(80)
        form.addRow(tr('New component name'), self.name)
        self.support = QtWidgets.QComboBox()
        self.support.setObjectName('mirrorComponentPlane')
        for label, selection in planes:
            self.support.addItem(label, selection)
        self.support.setCurrentIndex(2)
        form.addRow(tr('Mirror Plane'), self.support)
        self.offset = QtWidgets.QDoubleSpinBox()
        self.offset.setObjectName('mirrorComponentOffset')
        self.offset.setDecimals(6)
        self.offset.setRange(-1.e6 / self.factor, 1.e6 / self.factor)
        self.offset.setSuffix(' ' + units)
        form.addRow(tr('Offset'), self.offset)
        layout.addLayout(form)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.name.textChanged.connect(
            lambda text: self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(bool(text.strip())))
        layout.addWidget(self.buttons)

    def values(self):
        return self.name.text().strip(), self.support.currentData(), self.offset.value() * self.factor


def open_component_mirror(owner, occurrence=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph, part = manager.parametric_graph, manager.current_part
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    selection_message = 'Select one original independent local root component with no linked or nested copies.'
    try:
        if graph is None or part is not graph.latest_solid or manager.active_component_occurrence is not None:
            raise ValueError(selection_message)
        if occurrence is None:
            selected = tuple(identity for kind, identity in owner.model_browser.selected_object_keys()
                             if kind == 'component')
            if len(selected) != 1:
                raise ValueError(selection_message)
            occurrence, = selected
        records, _, _ = component_occurrence_projection(graph)
        match = next(((key, record) for key, record in records.items() if record.occurrence.identity == occurrence), None)
        if match is None or graph.feature_step(match[0]).kind != 'component_create':
            raise ValueError(selection_message)
        baseline, units = graph.to_data(), manager.document_units
        planes = [(axis, {'kind': 'world', 'plane': axis}) for axis in ('XY', 'XZ', 'YZ')]
        planes.extend((feature.name, {'kind': 'plane', 'feature_id': feature.id}) for feature in graph.features
                      if feature.kind == 'datum_plane' and isinstance(graph.results.get(feature.id), cad.Plane))
        dialog = ComponentMirrorDialog(match[1].definition.name, units, planes, owner.window, translate=tr)
        document = getattr(getattr(owner, 'documents', None), 'current', None)
        try:
            if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
                return False
            values = dialog.values()
        finally:
            dialog.deleteLater()
        if (not owner._direct_model_allowed() or manager.parametric_graph is not graph
                or manager.current_part is not part or graph.to_data() != baseline
                or getattr(getattr(owner, 'documents', None), 'current', None) is not document
                or manager.document_units != units or manager.active_component_occurrence is not None):
            raise ValueError('The component context changed. Open the command again.')
        candidate, _ = prepare_component_mirror(graph, occurrence, *values)
        manager.install_parametric_graph(candidate, preserve_camera=True)
        return True
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
