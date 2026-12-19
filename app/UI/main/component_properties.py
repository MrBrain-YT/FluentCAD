"""Component definition metadata plus its existing physical readout."""
from PySide6 import QtCore, QtWidgets

from UI.model.component_graph import (EXTERNAL_KIND, MAX_DESCRIPTION, component_projection, component_property_values,
                                      edit_component_properties)
from UI.model.document_units import LENGTH_UNITS
from UI.model.measurement import measure_component


class ComponentPropertiesDialog(QtWidgets.QDialog):
    def __init__(self, definition, measurements, units, parent=None, *, editable=True, translate=None):
        super().__init__(parent)
        self.tr_text = tr = translate or (lambda value: value)
        self.values = None
        self.editable = editable
        self.setWindowTitle(tr('Component Properties'))
        self.resize(430, 345)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(self._label(definition.name))
        form = QtWidgets.QFormLayout()
        self.part_number = QtWidgets.QLineEdit(definition.part_number)
        self.part_number.setAccessibleName(tr('Part Number'))
        self.part_number.setReadOnly(not editable)
        form.addRow(tr('Part Number'), self.part_number)
        self.description = QtWidgets.QPlainTextEdit(definition.description)
        self.description.setAccessibleName(tr('Description'))
        self.description.setReadOnly(not editable)
        self.description.setMaximumHeight(105)
        form.addRow(tr('Description'), self.description)
        layout.addLayout(form)
        if measurements is None:
            summary = [tr('Body measurements are unavailable for this component.')]
        else:
            count = measurements['count']
            summary = [f'{tr("Solid bodies")}: {count}']
            if count:
                scale = LENGTH_UNITS[units]
                summary.extend((f'{tr("Total solid volume")}: {measurements["volume"] / scale**3:.4f} {units}³',
                                f'{tr("Surface Area")}: {measurements["area"] / scale**2:.4f} {units}²',
                                tr('Separate solid volumes are added; overlaps are counted for each body.')))
                if measurements['mass'] is not None:
                    summary.append(f'{tr("Mass")}: {measurements["mass"]:.6g} kg')
                    point = ', '.join(f'{value / scale:.4f}' for value in measurements['center_of_mass'])
                    summary.append(f'{tr("Center of Mass")}: ({point}) {units}')
                else:
                    summary.append(tr('Mass is unavailable until every body has a physical material.'))
            else:
                summary.append(tr('This component has no assigned solid bodies.'))
        layout.addWidget(self._label('\n'.join(summary)))
        self.message = self._label('')
        self.message.setProperty('role', 'error')
        layout.addWidget(self.message)
        buttons = (QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
                   if editable else QtWidgets.QDialogButtonBox.Close)
        self.buttons = QtWidgets.QDialogButtonBox(buttons)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.part_number.textChanged.connect(self._validate)
        self.description.textChanged.connect(self._validate)
        self._validate()

    @staticmethod
    def _label(text):
        label = QtWidgets.QLabel(text)
        label.setWordWrap(True)
        label.setTextFormat(QtCore.Qt.PlainText)
        label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        return label

    def _validate(self, *_):
        if not self.editable:
            self.message.setText(self.tr_text('Activate Root to edit component properties.'))
            return False
        try:
            result = component_property_values(self.part_number.text(), self.description.toPlainText())
        except ValueError as exc:
            self.values = None
            self.message.setText(self.tr_text(str(exc)))
            self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        else:
            self.values = result
            self.message.setText(f'{len(self.description.toPlainText())} / {MAX_DESCRIPTION}')
            self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(True)
        return self.values is not None

    def accept(self):
        if self._validate():
            super().accept()


def open_component_properties(owner, occurrence_id):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda value: value)
    documents = getattr(owner, 'documents', None)
    document = getattr(documents, 'current', None)
    revision = graph.to_data() if graph is not None else None
    records, _ = component_projection(graph)
    record = next((entry for entry in records.values() if entry.occurrence.identity == occurrence_id), None)
    if record is None:
        owner.report_status(translate('Choose an active component.'))
        return False
    try:
        measurements = measure_component(manager, occurrence_id)
    except ValueError:
        measurements = None
    key = next(key for key, item in records.items() if item.occurrence.identity == occurrence_id)
    editable = (manager.active_component_occurrence is None and manager.current_part is graph.latest_solid and
                graph.feature_step(key).kind != EXTERNAL_KIND)
    dialog = ComponentPropertiesDialog(record.definition, measurements, manager.document_units, owner.window,
                                       editable=editable, translate=translate)
    try:
        from UI.main.panel_inputs import run_viewport_tool

        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or not editable:
            return False
        if (owner.action_manager is not manager or not owner._direct_model_allowed()
                or getattr(owner, 'documents', None) is not documents
                or getattr(documents, 'current', None) is not document
                or manager.parametric_graph is not graph or graph.to_data() != revision
                or manager.current_part is not graph.latest_solid or manager.active_component_occurrence is not None):
            raise ValueError('The component context changed. Open Properties again.')
        candidate = edit_component_properties(graph, occurrence_id, *dialog.values)
        if candidate is not graph:
            manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
            owner.report_status(translate('Component properties saved.'))
        return True
    except (ValueError, RuntimeError) as exc:
        owner.report_status(translate(str(exc)))
        return False
    finally:
        dialog.deleteLater()
