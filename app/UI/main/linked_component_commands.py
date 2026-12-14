"""Native Browser Copy / Paste for a definition in the same open design."""
from uuid import uuid4

from PySide6 import QtCore, QtGui, QtWidgets

from UI.model.component_graph import LINKED_KIND, component_projection
from UI.model.component_paste import source_component_bodies, suggested_offset
from UI.model.linked_occurrence import edit_linked_offset, prepare_linked_instance

MIME = 'application/x-fluentcad-local-component'


def _translate(owner):
    return getattr(getattr(owner, 'shell_language', None), 'text', lambda value: value)


def clipboard_occurrence(owner):
    saved = getattr(owner, '_component_clipboard', None)
    data = QtGui.QGuiApplication.clipboard().mimeData()
    manager = owner.action_manager
    graph = manager.parametric_graph
    if (not saved or data is None or not data.hasFormat(MIME) or bytes(data.data(MIME)) != saved[0]
            or graph is None or manager.current_part is not graph.latest_solid
            or manager.active_component_occurrence is not None):
        return None
    return saved[1] if any(record.occurrence.identity == saved[1]
                           for record in component_projection(graph)[0].values()) else None


def copy_component(owner, occurrence=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    if manager.active_component_occurrence is not None:
        return False
    if occurrence is None:
        selected = [identity for kind, identity in owner.model_browser.selected_object_keys() if kind == 'component']
        if len(selected) != 1:
            return False
        occurrence, = selected
    tr = _translate(owner)
    try:
        source_component_bodies(manager.parametric_graph, occurrence)
    except ValueError as exc:
        owner.report_status(tr(str(exc)))
        return False
    token = uuid4().hex.encode('ascii')
    data = QtCore.QMimeData()
    data.setData(MIME, token)
    owner._component_clipboard = token, occurrence
    QtGui.QGuiApplication.clipboard().setMimeData(data)
    owner.report_status(tr('Component copied. Paste to create another occurrence in this design.'))
    return True


class LinkedPlacementDialog(QtWidgets.QDialog):
    def __init__(self, name, units, offsets, parent=None, *, editing=False, translate=None):
        super().__init__(parent)
        from UI.model.document_units import LENGTH_UNITS

        tr = translate or (lambda value: value)
        self.factor = LENGTH_UNITS[units]
        self.setWindowTitle(tr('Edit Linked Position' if editing else 'Paste Linked Component'))
        self.setObjectName('linkedComponentPlacement')
        layout = QtWidgets.QVBoxLayout(self)
        note = QtWidgets.QLabel(name)
        note.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(note)
        explanation = QtWidgets.QLabel(tr('Enter a root XYZ offset from the original. The geometry stays linked.'))
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        form = QtWidgets.QFormLayout()
        self.fields = []
        for axis, initial in zip('XYZ', offsets, strict=True):
            spin = QtWidgets.QDoubleSpinBox(self)
            spin.setObjectName(f'linkedOffset{axis}')
            spin.setDecimals(6)
            spin.setRange(-1.e6 / self.factor, 1.e6 / self.factor)
            spin.setValue(initial / self.factor)
            spin.setSuffix(' ' + units)
            self.fields.append(spin)
            form.addRow(tr('Root {axis} offset').format(axis=axis), spin)
        layout.addLayout(form)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(tr('Apply' if editing else 'Paste'))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        for spin in self.fields:
            spin.valueChanged.connect(self.refresh)
        self.refresh()

    def offsets(self):
        return tuple(spin.value() * self.factor for spin in self.fields)

    def refresh(self):
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(any(abs(x) > 1.e-8 for x in self.offsets()))


def _paste_or_edit(owner, *, editing=None):
    if not owner._direct_model_allowed():
        return False
    manager = owner.action_manager
    graph = manager.parametric_graph
    if graph is None or graph.latest_solid is not manager.current_part or manager.active_component_occurrence is not None:
        return False
    tr = _translate(owner)
    part = manager.current_part
    baseline = graph.to_data()
    records, _ = component_projection(graph)
    try:
        if editing is None:
            occurrence = clipboard_occurrence(owner)
            if occurrence is None:
                return False
            selected, bodies = source_component_bodies(graph, occurrence)
            x = max((entry.occurrence.pose[3] for entry in records.values()
                     if entry.definition.identity == selected.definition.identity), default=0.)
            offsets = (x + suggested_offset(bodies), 0., 0.)
        else:
            step = graph.feature_step(editing)
            if step is None or step.kind != LINKED_KIND or editing not in records:
                return False
            selected, offsets = records[editing], step.parameters['offset']
        dialog = LinkedPlacementDialog(selected.definition.name, manager.document_units, offsets,
                                       owner.window, editing=editing is not None, translate=tr)
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return False
        if (manager.parametric_graph is not graph or manager.current_part is not part
                or graph.to_data() != baseline or not owner._direct_model_allowed()
                or manager.active_component_occurrence is not None):
            raise ValueError('The component context changed. Open the command again.')
        offset = dialog.offsets()
        if editing is None:
            if clipboard_occurrence(owner) != occurrence:
                raise ValueError('The copied component changed. Copy it again.')
            candidate, _ = prepare_linked_instance(graph, occurrence, offset)
        else:
            candidate = edit_linked_offset(graph, editing, offset)
        if candidate is not graph:
            manager.install_parametric_graph(candidate, preserve_camera=True)
            manager.plotter.reset_camera()
        return True
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False


def paste_component(owner):
    return _paste_or_edit(owner)


def paste_new_component(owner):
    from UI.main.component_commands import duplicate_component

    occurrence = clipboard_occurrence(owner)
    return False if occurrence is None else duplicate_component(owner, occurrence)


def edit_linked_position(owner, occurrence):
    graph = owner.action_manager.parametric_graph
    key = next((key for key, record in component_projection(graph)[0].items()
                if record.occurrence.identity == occurrence), None)
    return False if key is None else _paste_or_edit(owner, editing=key)
