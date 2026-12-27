"""User-reviewed selection, insertion, revision update and detachment of root solids."""

from pathlib import Path

from PySide6 import QtCore, QtWidgets

from UI.main.external_component_commands import (
    _current_path, _linked_source_allowed, _pick_source, _source_review, _translate, _unchanged,
)
from UI.model.derive_solid import (
    active_derive, derive_graph_digest, prepare_derive_break, prepare_derive_insert, prepare_derive_update,
    read_derive_source, review_derive_update,
)
from UI.model.document_units import LENGTH_UNITS
from UI.main.derive_parameter_dialog import DerivedParameterSelection, add_parameter_review
from UI.model.feature_graph import FeatureGraph


class DeriveBodySelectionDialog(QtWidgets.QDialog):
    def __init__(self, source, units, parent=None, *, translate=str, graph=None):
        super().__init__(parent)
        self.setObjectName('deriveBodySelection')
        self.setWindowTitle(translate('Insert Derive'))
        self.resize(610, 330)
        self.source = source
        factor = LENGTH_UNITS[units]
        layout = QtWidgets.QVBoxLayout(self)
        details = QtWidgets.QLabel(translate('Source: {name} · revision {rev}').format(
            name=source.basename, rev=source.revision[:12]))
        details.setTextFormat(QtCore.Qt.PlainText)
        details.setWordWrap(True)
        layout.addWidget(details)
        note = QtWidgets.QLabel(translate(
            'Check up to 16 bodies. Only checked geometry is linked, in its original coordinates.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = QtWidgets.QTableWidget(len(source.bodies), 4, self)
        self.table.setHorizontalHeaderLabels((translate('Derive'), translate('Source body'),
                                              translate('Size ({unit})').format(unit=units),
                                              translate('Volume ({unit}³)').format(unit=units)))
        self.table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        for row, body in enumerate(source.bodies):
            checkbox = QtWidgets.QTableWidgetItem()
            checkbox.setFlags(QtCore.Qt.ItemIsEnabled | QtCore.Qt.ItemIsUserCheckable | QtCore.Qt.ItemIsSelectable)
            checkbox.setCheckState(QtCore.Qt.Unchecked)
            self.table.setItem(row, 0, checkbox)
            label = QtWidgets.QTableWidgetItem(body.name)
            label.setToolTip(body.identity)
            self.table.setItem(row, 1, label)
            bounds = body.shape.bounding_box().size
            self.table.setItem(row, 2, QtWidgets.QTableWidgetItem(
                ' × '.join(f'{axis / factor:.6g}' for axis in (bounds.X, bounds.Y, bounds.Z))))
            self.table.setItem(row, 3, QtWidgets.QTableWidgetItem(f'{body.shape.volume / factor**3:.7g}'))
        layout.addWidget(self.table)
        self.parameter_selection = DerivedParameterSelection(source, graph, self, translate=translate)
        layout.addWidget(self.parameter_selection)
        if source.user_parameters:
            self.resize(690, 540)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.insert = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.insert.setText(translate('Link Selected Bodies'))
        self.insert.setEnabled(False)
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.table.itemChanged.connect(self._selection_changed)
        self.parameter_selection.table.itemChanged.connect(self._selection_changed)

    def _selection_changed(self, *_):
        self.insert.setEnabled(1 <= len(self.selected()) <= 16 and self.parameter_selection.validate())

    def selected(self):
        return tuple(body.identity for row, body in enumerate(self.source.bodies)
                     if self.table.item(row, 0).checkState() == QtCore.Qt.Checked)


class DeriveUpdateDialog(QtWidgets.QDialog):
    def __init__(self, source, prior, rows, units, parent=None, *, translate=str, parameter_before=None,
                 parameter_after=None, drawing_review=()):
        super().__init__(parent)
        self.setObjectName('deriveRevisionReview')
        self.setWindowTitle(translate('Review Derived Body Revision'))
        self.resize(550, 300)
        layout = QtWidgets.QVBoxLayout(self)
        label = QtWidgets.QLabel(translate('{name}\nPinned: {old} → reviewed: {new}').format(
            name=source.basename, old=prior[:12], new=source.revision[:12]))
        label.setTextFormat(QtCore.Qt.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        divisor = LENGTH_UNITS[units] ** 3
        self.table = QtWidgets.QTableWidget(len(rows), 3, self)
        self.table.setHorizontalHeaderLabels((translate('Source body'), translate('Pinned volume ({unit}³)').format(unit=units),
                                              translate('New volume ({unit}³)').format(unit=units)))
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        for r, (body, old_volume) in enumerate(rows):
            for c, text in enumerate((body.name, f'{old_volume / divisor:.7g}', f'{body.shape.volume / divisor:.7g}')):
                self.table.setItem(r, c, QtWidgets.QTableWidgetItem(text))
        layout.addWidget(self.table)
        if parameter_before is not None:
            self.parameter_review = add_parameter_review(layout, parameter_before, parameter_after, translate)
            if self.parameter_review is not None:
                self.resize(690, 510)
        if drawing_review:
            from UI.main.drawing_revision_review import DrawingRevisionReview

            layout.addWidget(DrawingRevisionReview(drawing_review, translate))
            self.setWindowTitle(translate('Review Drawing Source Update'))
        note = QtWidgets.QLabel(translate('Applies the reviewed drawing update. The source file will not change.'
                                         if drawing_review else
                                         'Updates only the selected bodies and linked parameters. The source file will not change.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(translate('Apply Update'))
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)


def _choose_bodies(owner, source, units, tr, *, from_source=False, graph=None):
    dialog = DeriveBodySelectionDialog(source, units, owner.window, translate=tr, graph=graph)
    if from_source:
        dialog.setWindowTitle(tr('Derive to New Design'))
        dialog.insert.setText(tr('Create Linked Design'))
    try:
        if dialog.exec() == QtWidgets.QDialog.Accepted:
            return dialog.selected(), dialog.parameter_selection.selections()
        return None
    finally:
        dialog.deleteLater()


def derive_to_new_design(owner):
    """Source-side Derive: create an unsaved result tab, never write either project."""
    from UI.main.document_tabs import Document

    if not _linked_source_allowed(owner):
        return False
    tr = _translate(owner)
    documents = owner.documents
    manager = owner.action_manager
    context = _source_review(owner)
    _, graph, part = context.model
    path = _current_path(owner)
    if (not path or graph is None or part is None or not owner._direct_model_allowed()
            or manager.active_component_occurrence is not None or not documents.can_switch()):
        owner.report_status(tr('Save the active parametric source project before deriving to a new design.'))
        return False
    prior = graph.to_data()
    try:
        source = read_derive_source(path)
        if derive_graph_digest(graph) != source.graph_digest:
            raise ValueError('The active design differs from its saved source. Save or reload it before deriving.')
        units = manager.document_units
        selected = _choose_bodies(owner, source, units, tr, from_source=True)
        if selected is None:
            return False
        if (not _unchanged(owner, context, prior) or _current_path(owner) != path
                or not documents.can_switch()):
            raise ValueError('The project changed. Open the Derive command again.')
        verified = read_derive_source(path)
        if verified.revision != source.revision:
            raise ValueError('The source file changed after selection. Open Derive again.')
        baseline = FeatureGraph()
        candidate, _ = prepare_derive_insert(baseline, source, *selected)
        new = Document(title=tr('{name} (Derived)').format(name=Path(path).stem), dirty=True, state={
            'graph': candidate, 'current': candidate.latest_solid,
            'units': units, 'history': {'undo': [baseline.to_data()], 'redo': []},
        })
        if not documents.add(new, reuse_blank=False):
            return False
        owner.report_status(tr('Opened a new unsaved design with {count} linked bodies.').format(count=len(selected[0])))
        return True
    except (OSError, RuntimeError, ValueError) as exc:
        owner.report_status(tr(str(exc)))
        return False


def insert_derive(owner):
    tr = _translate(owner)
    manager = owner.action_manager
    context = _source_review(owner)
    _, graph, part = context.model
    if (not owner._direct_model_allowed() or manager.active_component_occurrence is not None
            or graph is None and part is not None):
        owner.report_status(tr('Activate Root in a parametric project before inserting derived bodies.'))
        return False
    prior = graph.to_data() if graph is not None else None
    path = _pick_source(owner, 'Choose Derive Source')
    if not path or not _unchanged(owner, context, prior):
        return False
    try:
        source = read_derive_source(path, _current_path(owner))
        selected = _choose_bodies(owner, source, manager.document_units, tr, graph=graph)
        if selected is None:
            return False
        if not _unchanged(owner, context, prior):
            raise ValueError('The project changed. Open the Derive command again.')
        if read_derive_source(path, _current_path(owner)).revision != source.revision:
            raise ValueError('The source file changed after selection. Open Derive again.')
        baseline = graph if graph is not None else FeatureGraph()
        candidate, _ = prepare_derive_insert(baseline, source, *selected)
        manager.install_parametric_graph(candidate, preserve_camera=part is not None)
        if graph is None:
            manager.graph_undo.append(baseline.to_data())
        owner.report_status(tr('Inserted {count} linked derived bodies.').format(count=len(selected[0])))
        return True
    except (OSError, RuntimeError, ValueError) as exc:
        owner.report_status(tr(str(exc)))
        return False


def _confirm_detach(owner, tr):
    box = QtWidgets.QMessageBox(owner.window)
    box.setObjectName('deriveBreakReview')
    box.setWindowTitle(tr('Break Derive Link'))
    box.setTextFormat(QtCore.Qt.PlainText)
    box.setText(tr('Keep the derived solids and linked parameters as local data and stop receiving source revisions?'))
    box.setInformativeText(tr('The source file and current geometry will not change. Undo restores the Derive link.'))
    box.setStandardButtons(QtWidgets.QMessageBox.Ok | QtWidgets.QMessageBox.Cancel)
    box.setDefaultButton(QtWidgets.QMessageBox.Cancel)
    box.button(QtWidgets.QMessageBox.Ok).setText(tr('Break Link'))
    try:
        return box.exec() == QtWidgets.QMessageBox.Ok
    finally:
        box.deleteLater()


def derive_command(owner, feature_id, operation, *, viewport_review=False):
    tr = _translate(owner)
    manager = owner.action_manager
    context = _source_review(owner)
    graph = context.graph
    if graph is None or not owner._direct_model_allowed() or manager.active_component_occurrence is not None:
        return False
    prior = graph.to_data()
    target_path, target_units = _current_path(owner), manager.document_units
    try:
        step = active_derive(graph, feature_id)
        if operation == 'update':
            path = _pick_source(owner, 'Choose Derive Source Revision')
            if not path or not _unchanged(owner, context, prior):
                return False
            source = read_derive_source(path, _current_path(owner))
            _, selected = review_derive_update(graph, feature_id, source)
            candidate = prepare_derive_update(graph, feature_id, source)
            if candidate is graph:
                owner.report_status(tr('The selected revision is already pinned.'))
                return True
            drawing_review = ()
            if viewport_review:
                from UI.model.drawing_revision_review import compare_linked_drawing_sheets

                drawing_review = compare_linked_drawing_sheets(graph, candidate, step.id)
            args = step.parameters
            old_solids = graph.results[step.id].solids()[-len(selected):]
            rows = tuple((body, old.volume) for body, old in zip(selected, old_solids, strict=True))
            dialog = DeriveUpdateDialog(source, args['revision'], rows, manager.document_units, owner.window,
                                        translate=tr, parameter_before=args,
                                        parameter_after=candidate.feature_step(feature_id).parameters,
                                        drawing_review=drawing_review)
            try:
                result = owner.exec_viewport_tool(dialog) if viewport_review else dialog.exec()
                if result != QtWidgets.QDialog.Accepted:
                    return False
            finally:
                dialog.deleteLater()
            if (owner.action_manager is not manager or not _unchanged(owner, context, prior)
                    or _current_path(owner) != target_path or manager.document_units != target_units):
                raise ValueError('The project changed. Open the Derive command again.')
            if read_derive_source(path, target_path).revision != source.revision:
                raise ValueError('The saved design changed after preview. Review the revision again.')
        elif operation == 'detach':
            if not _confirm_detach(owner, tr):
                return False
            candidate = prepare_derive_break(graph, feature_id)
        else:
            return False
        if not _unchanged(owner, context, prior):
            raise ValueError('The project changed. Open the Derive command again.')
        manager.install_parametric_graph(candidate, preserve_camera=True)
        owner.report_status(tr('Updated the selected derived bodies.' if operation == 'update' else
                               'Derived bodies are local. The source file was not changed.'))
        return True
    except (OSError, RuntimeError, ValueError) as exc:
        owner.report_status(tr(str(exc)))
        return False
