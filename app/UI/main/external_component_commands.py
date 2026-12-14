"""Explicit pick, preview and atomic update of a pinned local source project."""

from pathlib import Path

from PySide6 import QtCore, QtWidgets

from UI.model.component_graph import EXTERNAL_KIND, component_projection
from UI.model.external_component import (
    edit_external_position, prepare_external_insert, prepare_external_update,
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
                 units, parent=None, *, translate=None):
        super().__init__(parent)
        from UI.model.document_units import LENGTH_UNITS

        tr = translate or (lambda value: value)
        unit_volume = LENGTH_UNITS[units] ** 3
        self.setObjectName('externalRevisionReview')
        self.setWindowTitle(tr('Review External Update'))
        layout = QtWidgets.QVBoxLayout(self)
        details = QtWidgets.QLabel(tr('{name}\nPinned revision: {old}\nSelected revision: {new}\nReviewed bodies: {count}').format(
            name=basename, old=old_revision[:12], new=new_revision[:12], count=count))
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
        manager.install_parametric_graph(candidate, preserve_camera=True)
        if graph is None:
            manager.graph_undo.append(baseline.to_data())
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
        if command == 'position':
            dialog = ExternalPositionDialog(args['basename'], manager.document_units, args['offset'], args['angles'],
                                            owner.window, editing=True, translate=tr)
            if dialog.exec() != QtWidgets.QDialog.Accepted:
                return False
            if not _unchanged(owner, context, prior):
                raise ValueError('The assembly changed. Open the external component command again.')
            candidate = edit_external_position(graph, saved.id, *dialog.values())
        elif command in ('open', 'update'):
            path = _pick_source(owner, 'Open External Source' if command == 'open' else 'Choose the External Source Revision')
            if not path or not _unchanged(owner, context, prior):
                return False
            chosen = validated_selection(path, _current_path(owner))
            revision = read_external_revision(chosen, _current_path(owner))
            if command == 'open':
                # Opening the verified source does not apply its revision.
                require_same_source(saved, revision)
                return owner.documents.open_file(path=str(chosen))
            candidate = prepare_external_update(graph, saved.id, revision)
            if candidate is graph:
                owner.report_status(tr('The selected revision is already pinned.'))
                return True
            occurrence_indices = manager.project_selection.component_index()[1].get(occurrence, ())
            volume = sum(manager.current_part.solids()[index].volume for index in occurrence_indices)
            dialog = ExternalRevisionDialog(revision.basename, args['revision'], revision.revision,
                                            len(revision.members), volume, revision.volume, manager.document_units,
                                            owner.window, translate=tr)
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
