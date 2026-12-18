"""Explicit pick, preview and atomic update of a pinned local source project."""

from pathlib import Path

from PySide6 import QtCore, QtWidgets

from UI.model.component_graph import EXTERNAL_KIND, component_projection
from UI.model.external_component import (
    edit_external_position, prepare_chosen_external_revision, prepare_external_break_link,
    prepare_external_insert, prepare_external_replacement, prepare_external_update,
    read_external_revision, require_same_source, validated_selection,
)
from UI.model.feature_graph import FeatureGraph


def _translate(owner):
    return getattr(getattr(owner, 'shell_language', None), 'text', lambda value: value)


def _current_document(owner):
    return getattr(getattr(owner, 'documents', None), 'current', None)


def _current_path(owner):
    document = _current_document(owner)
    return getattr(document, 'path', None) or getattr(owner, 'document_path', None)


def _pick_source(owner, title):
    tr = _translate(owner)
    current = _current_path(owner)
    directory = str(Path(current).parent) if current else ''
    path, _ = QtWidgets.QFileDialog.getOpenFileName(
        owner.window, tr(title), directory, tr('FluentCAD model (*.fcad)'))
    return path or None


def _document_context(owner):
    manager = owner.action_manager
    return (_current_document(owner), manager.parametric_graph, manager.current_part)


def _unchanged(owner, context, prior_data):
    current = _document_context(owner)
    return (all(before is after for before, after in zip(context, current, strict=True)) and
            (current[1] is None or current[1].to_data() == prior_data) and
            owner._direct_model_allowed() and owner.action_manager.active_component_occurrence is None)


class ExternalPositionDialog(QtWidgets.QDialog):
    """Bounded six numeric offsets around the source design origin."""
    def __init__(self, label, units, offsets, angles, parent=None, *, editing=False, translate=None):
        super().__init__(parent)
        from UI.model.document_units import LENGTH_UNITS

        tr = translate or (lambda value: value)
        self.factor = LENGTH_UNITS[units]
        self.setObjectName('externalComponentPosition')
        self.setWindowTitle(tr('Edit External Position' if editing else 'Initial Position'))
        layout = QtWidgets.QVBoxLayout(self)
        heading = QtWidgets.QLabel(label)
        heading.setTextFormat(QtCore.Qt.PlainText)
        heading.setWordWrap(True)
        layout.addWidget(heading)
        note = QtWidgets.QLabel(tr('Rotate about the source origin, then translate along the root axes.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        form = QtWidgets.QFormLayout()
        self.offset_fields, self.angle_fields = [], []
        for index, axis in enumerate('XYZ'):
            for category, fields, values, factor, limit, suffix, caption in (
                ('Offset', self.offset_fields, offsets, self.factor, 1.e6, ' ' + units, 'Root {axis} offset'),
                ('Angle', self.angle_fields, angles, 1., 360., '°', 'Root {axis} angle'),
            ):
                spin = QtWidgets.QDoubleSpinBox(self)
                spin.setObjectName(f'external{category}{axis}')
                spin.setDecimals(6)
                spin.setRange(-limit / factor, limit / factor)
                spin.setSuffix(suffix)
                spin.setValue(values[index] / factor)
                fields.append(spin)
                form.addRow(tr(caption).format(axis=axis), spin)
        layout.addLayout(form)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(tr('Apply' if editing else 'Insert'))
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def values(self):
        return tuple(field.value() * self.factor for field in self.offset_fields), tuple(
            field.value() for field in self.angle_fields)


class ExternalRevisionDialog(QtWidgets.QDialog):
    def __init__(self, basename, old_revision, new_revision, count, old_volume, new_volume,
                 units, parent=None, *, translate=None, replacing=False, old_count=None):
        super().__init__(parent)
        from UI.model.document_units import LENGTH_UNITS

        tr = translate or (lambda value: value)
        unit_volume = LENGTH_UNITS[units] ** 3
        self.setObjectName('externalRevisionReview')
        self.setWindowTitle(tr('Review External Replacement' if replacing else 'Review External Update'))
        layout = QtWidgets.QVBoxLayout(self)
        displayed_count = f'{old_count} → {count}' if replacing else str(count)
        details = QtWidgets.QLabel(tr('{name}\nPinned revision: {old}\nSelected revision: {new}\nReviewed bodies: {count}').format(
            name=basename, old=old_revision[:12], new=new_revision[:12], count=displayed_count))
        details.setTextFormat(QtCore.Qt.PlainText)
        details.setWordWrap(True)
        layout.addWidget(details)
        volume = QtWidgets.QLabel(tr('Solid volume: {old} → {new} {units}³').format(
            old=f'{old_volume / unit_volume:.8g}', new=f'{new_volume / unit_volume:.8g}', units=units))
        volume.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(volume)
        note = QtWidgets.QLabel(tr('Only this assembly reference will change. The source file will not be edited.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(tr('Apply Update'))
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)


class SavedExternalRevisionsDialog(QtWidgets.QDialog):
    def __init__(self, choices, current, omitted, units, parent=None, *, translate=None):
        super().__init__(parent)
        from UI.model.document_units import LENGTH_UNITS

        tr = translate or (lambda value: value)
        unit = LENGTH_UNITS[units] ** 3
        self.setWindowTitle(tr('Choose Saved External Revision'))
        self.setObjectName('savedExternalRevisions')
        self.resize(520, 295)
        layout = QtWidgets.QVBoxLayout(self)
        notice = QtWidgets.QLabel(tr('Only the files you selected are listed. No folder or online history is scanned.'))
        notice.setWordWrap(True)
        layout.addWidget(notice)
        if omitted:
            note = QtWidgets.QLabel(tr('{count} unreadable or unrelated files were not included.').format(count=omitted))
            note.setWordWrap(True)
            layout.addWidget(note)
        self.table = QtWidgets.QTableWidget(len(choices), 3)
        self.table.setHorizontalHeaderLabels((tr('Saved file'), tr('Revision'), tr('Solid volume')))
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.choices = choices
        for row, revision in enumerate(choices):
            label = revision.revision[:12] + (tr(' · current') if revision.revision == current else '')
            for col, value in enumerate((revision.basename, label, f'{revision.volume / unit:.8g} {units}³')):
                self.table.setItem(row, col, QtWidgets.QTableWidgetItem(value))
        layout.addWidget(self.table)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(tr('Use Revision'))
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        self.table.itemSelectionChanged.connect(lambda: self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(
            bool(self.table.selectedItems())))
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(False)
        layout.addWidget(self.buttons)

    def revision(self):
        row = self.table.currentRow()
        return self.choices[row] if self.table.selectedItems() and row >= 0 else None


def _selected_revisions(owner, saved):
    tr = _translate(owner)
    current = _current_path(owner)
    directory = str(Path(current).parent) if current else ''
    paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
        owner.window, tr('Choose Saved External Revision'), directory, tr('FluentCAD model (*.fcad)'))
    if not paths:
        return None
    if len(paths) > 8:
        raise ValueError('Choose at most eight saved .fcad revisions.')
    choices, omitted = {}, 0
    for path in paths:
        try:
            revision = read_external_revision(path, current)
        except (OSError, ValueError, RuntimeError):
            omitted += 1
            continue
        if revision.source != saved.parameters['source']:
            omitted += 1
            continue
        choices.setdefault(revision.revision, revision)
    if not choices:
        raise ValueError('None of the selected files match the reviewed source bodies.')
    dialog = SavedExternalRevisionsDialog(tuple(choices.values()), saved.parameters['revision'], omitted,
                                          owner.action_manager.document_units, owner.window, translate=tr)
    return dialog.revision() if dialog.exec() == QtWidgets.QDialog.Accepted else None


def _lookup(owner, occurrence):
    manager = owner.action_manager
    graph = manager.parametric_graph
    if not owner._direct_model_allowed() or graph is None or manager.active_component_occurrence is not None:
        return None
    for key, entry in component_projection(graph)[0].items():
        if entry.occurrence.identity == occurrence:
            step = graph.feature_step(key)
            return step if step.kind == EXTERNAL_KIND else None
    return None


def insert_external_component(owner):
    tr = _translate(owner)
    manager = owner.action_manager
    _, graph, part = context = _document_context(owner)
    if (not owner._direct_model_allowed() or manager.active_component_occurrence is not None
            or graph is None and part is not None):
        owner.report_status(tr('Activate Root in a parametric design before inserting an external component.'))
        return False
    prior = graph.to_data() if graph is not None else None
    path = _pick_source(owner, 'Insert External Component')
    if not path or not _unchanged(owner, context, prior):
        return False
    try:
        revision = read_external_revision(path, _current_path(owner))
        dialog = ExternalPositionDialog(revision.basename, manager.document_units, (0., 0., 0.), (0., 0., 0.),
                                        owner.window, translate=tr)
        if dialog.exec() != QtWidgets.QDialog.Accepted:
            return False
        if not _unchanged(owner, context, prior):
            raise ValueError('The assembly changed. Open the external component command again.')
        baseline = graph if graph is not None else FeatureGraph()
        candidate, _ = prepare_external_insert(baseline, revision, *dialog.values())
        manager.install_parametric_graph(candidate, preserve_camera=True,
                                         initial_undo=baseline if graph is None else None)
        manager.plotter.reset_camera()
        return True
    except (OSError, ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False


def external_command(owner, occurrence, command):
    tr = _translate(owner)
    saved = _lookup(owner, occurrence)
    if saved is None:
        return False
    _, graph, _ = context = _document_context(owner)
    manager = owner.action_manager
    prior = graph.to_data()
    args = saved.parameters
    try:
        if command == 'edit_in_place':
            from UI.main.external_edit_in_place import edit_in_place
            return edit_in_place(owner, saved, context, prior)
        if command in ('create_context', 'refresh_context'):
            from UI.main.assembly_context import review_assembly_context
            return review_assembly_context(owner, saved, context, prior, refresh=command == 'refresh_context')
        if command == 'position':
            dialog = ExternalPositionDialog(args['basename'], manager.document_units, args['offset'], args['angles'],
                                            owner.window, editing=True, translate=tr)
            if dialog.exec() != QtWidgets.QDialog.Accepted:
                return False
            if not _unchanged(owner, context, prior):
                raise ValueError('The assembly changed. Open the external component command again.')
            candidate = edit_external_position(graph, saved.id, *dialog.values())
        elif command == 'choose_revision':
            revision = _selected_revisions(owner, saved)
            if revision is None:
                return False
            if not _unchanged(owner, context, prior):
                raise ValueError('The assembly changed. Open the external component command again.')
            candidate = prepare_chosen_external_revision(graph, saved.id, revision)
        elif command == 'break_link':
            box = QtWidgets.QMessageBox(owner.window)
            box.setWindowTitle(tr('Break External Link'))
            box.setTextFormat(QtCore.Qt.PlainText)
            box.setText(tr('Keep the current geometry as a local component and stop updates from this file?'))
            box.setInformativeText(tr('The source file will not change. Undo restores the external link.'))
            box.setStandardButtons(QtWidgets.QMessageBox.Ok | QtWidgets.QMessageBox.Cancel)
            box.setDefaultButton(QtWidgets.QMessageBox.Cancel)
            box.button(QtWidgets.QMessageBox.Ok).setText(tr('Break Link'))
            if box.exec() != QtWidgets.QMessageBox.Ok:
                return False
            if not _unchanged(owner, context, prior):
                raise ValueError('The assembly changed. Open the external component command again.')
            candidate = prepare_external_break_link(graph, saved.id)
        elif command in ('open', 'update', 'replace'):
            captions = {'open': 'Open External Source', 'update': 'Choose the External Source Revision',
                        'replace': 'Choose a Replacement Source'}
            path = _pick_source(owner, captions[command])
            if not path or not _unchanged(owner, context, prior):
                return False
            chosen = validated_selection(path, _current_path(owner))
            revision = read_external_revision(chosen, _current_path(owner))
            if command == 'open':
                # Opening the verified source does not apply its revision.
                require_same_source(saved, revision)
                return owner.documents.open_file(path=str(chosen))
            replacing = command == 'replace'
            candidate = (prepare_external_replacement if replacing else prepare_external_update)(
                graph, saved.id, revision)
            if candidate is graph:
                owner.report_status(tr('The selected revision is already pinned.'))
                return True
            occurrence_indices = manager.project_selection.component_index()[1].get(occurrence, ())
            volume = sum(manager.current_part.solids()[index].volume for index in occurrence_indices)
            dialog = ExternalRevisionDialog(revision.basename, args['revision'], revision.revision,
                                            len(revision.members), volume, revision.volume, manager.document_units,
                                            owner.window, translate=tr, replacing=replacing,
                                            old_count=len(args['members']))
            if dialog.exec() != QtWidgets.QDialog.Accepted:
                return False
            if not _unchanged(owner, context, prior):
                raise ValueError('The assembly changed. Open the external component command again.')
        else:
            return False
        if candidate is not graph:
            manager.install_parametric_graph(candidate, preserve_camera=True)
        return True
    except (OSError, ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
