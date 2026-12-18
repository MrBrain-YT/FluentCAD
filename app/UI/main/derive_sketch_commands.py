"""Native Insert Derive Sketch, reviewed update and true local Break Link."""

from PySide6 import QtCore, QtWidgets

from UI.main.external_component_commands import (
    _current_path, _document_context, _pick_source, _translate, _unchanged,
)
from UI.model.derive_sketch import (
    active_derive_sketch, prepare_derive_sketch_break, prepare_derive_sketch_insert,
    prepare_derive_sketch_update, read_derive_sketch_source,
)
from UI.model.document_units import LENGTH_UNITS
from UI.model.feature_graph import FeatureGraph


class DerivedSketchChoice(QtWidgets.QDialog):
    def __init__(self, source, units, parent=None, *, translate=str):
        super().__init__(parent)
        self.source = source
        self.setObjectName('derivedSketchChoice')
        self.setWindowTitle(translate('Insert Derived Sketch'))
        self.resize(525, 315)
        layout = QtWidgets.QVBoxLayout(self)
        header = QtWidgets.QLabel(translate('Source: {name} · revision {rev}').format(
            name=source.basename, rev=source.revision[:12]))
        header.setTextFormat(QtCore.Qt.PlainText)
        header.setWordWrap(True)
        layout.addWidget(header)
        if source.unsupported:
            notice = QtWidgets.QLabel(translate('{count} sketches could not be linked by this version.').format(
                count=source.unsupported))
            notice.setWordWrap(True)
            layout.addWidget(notice)
        self.table = QtWidgets.QTableWidget(len(source.sketches), 3)
        self.table.setHorizontalHeaderLabels((translate('Source sketch'), translate('Closed regions'),
                                              translate('Profile area ({unit}²)').format(unit=units)))
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        divisor = LENGTH_UNITS[units] ** 2
        for row, sketch in enumerate(source.sketches):
            cells = [sketch.name, str(len(sketch.profile_keys)), f'{sketch.profile_area / divisor:.7g}']
            for column, label in enumerate(cells):
                cell = QtWidgets.QTableWidgetItem(label)
                if column == 0:
                    cell.setToolTip(sketch.identity)
                self.table.setItem(row, column, cell)
        layout.addWidget(self.table)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.accept_button = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.accept_button.setText(translate('Link Selected Sketch'))
        self.accept_button.setEnabled(False)
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.table.itemSelectionChanged.connect(lambda: self.accept_button.setEnabled(self.identity() is not None))
        layout.addWidget(self.buttons)

    def identity(self):
        row = self.table.currentRow()
        return self.source.sketches[row].identity if row >= 0 and self.table.selectedItems() else None


def _review(owner, *, name, text, details, button):
    tr = _translate(owner)
    dialog = QtWidgets.QMessageBox(owner.window)
    dialog.setWindowTitle(tr(name))
    dialog.setTextFormat(QtCore.Qt.PlainText)
    dialog.setText(text)
    dialog.setInformativeText(details)
    dialog.setStandardButtons(QtWidgets.QMessageBox.Ok | QtWidgets.QMessageBox.Cancel)
    dialog.setDefaultButton(QtWidgets.QMessageBox.Cancel)
    dialog.button(QtWidgets.QMessageBox.Ok).setText(tr(button))
    try:
        return dialog.exec() == QtWidgets.QMessageBox.Ok
    finally:
        dialog.deleteLater()


def insert_derived_sketch(owner):
    tr = _translate(owner)
    manager = owner.action_manager
    _, graph, part = context = _document_context(owner)
    if (not owner._direct_model_allowed() or manager.active_component_occurrence is not None
            or graph is None and part is not None):
        owner.report_status(tr('Activate Root in a parametric project before inserting a derived sketch.'))
        return False
    prior = graph.to_data() if graph is not None else None
    path = _pick_source(owner, 'Choose Derived Sketch Source')
    if not path or not _unchanged(owner, context, prior):
        return False
    try:
        source = read_derive_sketch_source(path, _current_path(owner))
        dialog = DerivedSketchChoice(source, manager.document_units, owner.window, translate=tr)
        try:
            if dialog.exec() != QtWidgets.QDialog.Accepted or (identity := dialog.identity()) is None:
                return False
        finally:
            dialog.deleteLater()
        if not _unchanged(owner, context, prior):
            raise ValueError('The project changed. Open the Derive command again.')
        baseline = graph if graph is not None else FeatureGraph()
        candidate, key = prepare_derive_sketch_insert(baseline, source, identity)
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=part is not None,
                                         initial_undo=baseline if graph is None else None)
        manager.show_browser_sketch(key)
        if graph is None or not graph.features:
            manager.plotter.reset_camera()
        manager.timeline_callback()
        owner.report_status(tr('Linked the selected sketch. Choose a closed region to extrude it.'))
        return True
    except (OSError, RuntimeError, ValueError) as exc:
        owner.report_status(tr(str(exc)))
        return False


def derived_sketch_command(owner, identity, operation):
    tr = _translate(owner)
    manager = owner.action_manager
    _, graph, _ = context = _document_context(owner)
    if graph is None or not owner._direct_model_allowed() or manager.active_component_occurrence is not None:
        return False
    prior = graph.to_data()
    try:
        step = active_derive_sketch(graph, identity)
        args = step.parameters
        if operation == 'update':
            path = _pick_source(owner, 'Choose Derived Sketch Revision')
            if not path or not _unchanged(owner, context, prior):
                return False
            source = read_derive_sketch_source(path, _current_path(owner))
            candidate = prepare_derive_sketch_update(graph, identity, source)
            if candidate is graph:
                owner.report_status(tr('The selected revision is already pinned.'))
                return True
            divisor = LENGTH_UNITS[manager.document_units] ** 2
            old_sketch, new_sketch = graph.results[identity], candidate.results[identity]
            lines = [tr('Region {index}: {old} → {new} {unit}²').format(
                index=i + 1, old=f'{old.area / divisor:.7g}', new=f'{new.area / divisor:.7g}', unit=manager.document_units)
                for i, (old, new) in enumerate(zip(old_sketch.profiles, new_sketch.profiles, strict=True))
                if abs(old.area - new.area) > 1.e-8]
            if len(lines) > 8:
                lines = lines[:8] + [tr('{count} more changed regions').format(count=len(lines) - 8)]
            if args['frame'] != candidate.feature_step(identity).parameters['frame']:
                lines.append(tr('The sketch plane position or orientation changed.'))
            lines.append(tr('The source file will not be changed.'))
            if not _review(owner, name='Review Derived Sketch Revision',
                           text=tr('{name}\nPinned: {old} → reviewed: {new}').format(
                               name=source.basename, old=args['revision'][:12], new=source.revision[:12]),
                           details='\n'.join(lines), button='Apply Update'):
                return False
        elif operation == 'detach':
            if not _review(owner, name='Break Derived Sketch Link',
                           text=tr('Keep this as an editable local sketch and stop updating it from the source?'),
                           details=tr('Dependent features keep their sketch. Undo restores the link. The source file is not edited.'),
                           button='Break Link'):
                return False
            candidate = prepare_derive_sketch_break(graph, identity)
        else:
            return False
        if not _unchanged(owner, context, prior):
            raise ValueError('The project changed. Open the Derive command again.')
        was_shown = any(manager.object_visibility.intent(actor)
                        for actor in manager.sketch_spatial_by_feature.get(identity, ()))
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
        if was_shown:
            manager.show_browser_sketch(identity)
            manager.timeline_callback()
        owner.report_status(tr('Updated the derived sketch and its dependent operations.' if operation == 'update' else
                               'The sketch is now editable in this project.'))
        return True
    except (OSError, RuntimeError, ValueError) as exc:
        owner.report_status(tr(str(exc)))
        return False
