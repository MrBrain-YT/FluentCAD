"""Native insert/review/update/detach commands for parameter-only Derive."""
from PySide6 import QtCore, QtWidgets

from UI.main.derive_parameter_dialog import DerivedParameterSelection, add_parameter_review
from UI.main.external_component_commands import (
    _current_path, _pick_source, _source_review, _translate, _unchanged,
)
from UI.model.derive_parameter_pin import (
    active_parameter_pin, prepare_parameter_pin, prepare_parameter_pin_break,
    prepare_parameter_pin_revision, read_parameter_source,
)
from UI.model.design_intent import ASSEMBLY_DESIGN
from UI.model.feature_graph import FeatureGraph


class ParameterPinSelectionDialog(QtWidgets.QDialog):
    def __init__(self, source, graph, parent=None, *, translate=str):
        super().__init__(parent)
        self.setObjectName('deriveParameterPinSelection')
        self.setWindowTitle(translate('Insert Derived User Parameters'))
        self.resize(690, 360)
        layout = QtWidgets.QVBoxLayout(self)
        heading = QtWidgets.QLabel(translate('Source: {name} · revision {rev}').format(
            name=source.basename, rev=source.revision[:12]))
        heading.setTextFormat(QtCore.Qt.PlainText)
        heading.setWordWrap(True)
        layout.addWidget(heading)
        self.selection = DerivedParameterSelection(source, graph, self, translate=translate)
        self.selection.setTitle(translate('Select User Parameters'))
        layout.addWidget(self.selection)
        notice = QtWidgets.QLabel(translate('Only selected values are linked. No source geometry is copied.'))
        notice.setWordWrap(True)
        layout.addWidget(notice)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(translate('Link Selected Parameters'))
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.selection.table.itemChanged.connect(self.validate)
        layout.addWidget(self.buttons)
        self.validate()

    def validate(self, *_):
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(
            bool(self.selection.selections()) and self.selection.validate())

    def accept(self):
        if self.selection.selections() and self.selection.validate():
            super().accept()


class ParameterPinRevisionDialog(QtWidgets.QDialog):
    def __init__(self, before, after, parent=None, *, translate=str):
        super().__init__(parent)
        self.setObjectName('deriveParameterPinRevision')
        self.setWindowTitle(translate('Review Derived Parameter Revision'))
        self.resize(690, 350)
        layout = QtWidgets.QVBoxLayout(self)
        heading = QtWidgets.QLabel(translate('{name}\nPinned: {old} → reviewed: {new}').format(
            name=before['basename'], old=before['revision'][:12], new=after['revision'][:12]))
        heading.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(heading)
        self.table = add_parameter_review(layout, before, after, translate)
        notice = QtWidgets.QLabel(translate('Dependent local operations will rebuild using the reviewed values.'))
        notice.setWordWrap(True)
        layout.addWidget(notice)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(translate('Apply Update'))
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)


def _eligible(owner, graph, part):
    return (owner._direct_model_allowed()
            and owner.action_manager.active_component_occurrence is None
            and (graph is None and part is None
                 or graph is not None and graph.design_intent != ASSEMBLY_DESIGN))


def insert_parameter_pin(owner):
    tr = _translate(owner)
    manager = owner.action_manager
    context = _source_review(owner)
    _, graph, part = context.model
    if not _eligible(owner, graph, part):
        owner.report_status(tr('Activate Root in a Part or Hybrid Design before linking user parameters.'))
        return False
    prior = graph.to_data() if graph is not None else None
    path = _pick_source(owner, 'Choose Derived Parameter Source')
    if not path or not _unchanged(owner, context, prior):
        return False
    try:
        source = read_parameter_source(path, _current_path(owner))
        baseline = graph if graph is not None else FeatureGraph()
        dialog = ParameterPinSelectionDialog(source, baseline, owner.window, translate=tr)
        try:
            if dialog.exec() != QtWidgets.QDialog.Accepted:
                return False
            selections = dialog.selection.selections()
        finally:
            dialog.deleteLater()
        if not _unchanged(owner, context, prior):
            raise ValueError('The project changed. Open the Derive command again.')
        if read_parameter_source(path, _current_path(owner)).revision != source.revision:
            raise ValueError('The source file changed after selection. Open Derive again.')
        candidate, _ = prepare_parameter_pin(baseline, source, selections)
        manager.install_parametric_graph(candidate, allow_empty=True,
                                         preserve_camera=part is not None,
                                         initial_undo=baseline if graph is None else None)
        owner.report_status(tr('Linked {count} user parameters without copying source geometry.').format(
            count=len(selections)))
        return True
    except (OSError, RuntimeError, ValueError) as exc:
        owner.report_status(tr(str(exc)))
        return False


def parameter_pin_command(owner, identity, operation):
    tr = _translate(owner)
    manager = owner.action_manager
    context = _source_review(owner)
    _, graph, part = context.model
    if graph is None or not _eligible(owner, graph, part):
        return False
    prior = graph.to_data()
    try:
        step = active_parameter_pin(graph, identity)
        if operation == 'update':
            path = _pick_source(owner, 'Choose Derived Parameter Revision')
            if not path or not _unchanged(owner, context, prior):
                return False
            source = read_parameter_source(path, _current_path(owner))
            candidate = prepare_parameter_pin_revision(graph, identity, source)
            if candidate is graph:
                owner.report_status(tr('The selected revision is already pinned.'))
                return True
            dialog = ParameterPinRevisionDialog(step.parameters, candidate.feature_step(identity).parameters,
                                                owner.window, translate=tr)
            try:
                if dialog.exec() != QtWidgets.QDialog.Accepted:
                    return False
            finally:
                dialog.deleteLater()
            if not _unchanged(owner, context, prior):
                raise ValueError('The project changed. Open the Derive command again.')
            if read_parameter_source(path, _current_path(owner)).revision != source.revision:
                raise ValueError('The saved design changed after preview. Review the revision again.')
        elif operation == 'detach':
            dialog = QtWidgets.QMessageBox(owner.window)
            dialog.setWindowTitle(tr('Break Derived Parameter Link'))
            dialog.setText(tr('Keep the current parameter values as editable local constants?'))
            dialog.setInformativeText(tr('The source file will not change. Undo restores the link.'))
            dialog.setStandardButtons(QtWidgets.QMessageBox.Ok | QtWidgets.QMessageBox.Cancel)
            dialog.setDefaultButton(QtWidgets.QMessageBox.Cancel)
            try:
                if dialog.exec() != QtWidgets.QMessageBox.Ok:
                    return False
            finally:
                dialog.deleteLater()
            candidate = prepare_parameter_pin_break(graph, identity)
        else:
            return False
        if not _unchanged(owner, context, prior):
            raise ValueError('The project changed. Open the Derive command again.')
        manager.install_parametric_graph(candidate, preserve_camera=True, allow_empty=True)
        owner.report_status(tr('Updated linked user parameters.' if operation == 'update' else
                               'The selected parameters are now editable local constants.'))
        return True
    except (OSError, RuntimeError, ValueError) as exc:
        owner.report_status(tr(str(exc)))
        return False
