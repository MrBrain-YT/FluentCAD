"""Explicit pick, preview and atomic update of a pinned local source project."""

from dataclasses import dataclass
from hashlib import sha256
import math
from pathlib import Path

import build123d as cad
from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.main.project_access_mode import ProjectAccessMode, project_access
from UI.model.component_graph import EXTERNAL_KIND, component_projection
from UI.model.construction_geometry import ANGLE_PLANE, OFFSET_TO_OBJECT
from UI.model.external_component import (
    edit_external_position, external_member_ids, prepare_chosen_external_revision, prepare_external_break_link,
    prepare_external_insert, prepare_external_replacement, prepare_external_update,
    read_external_revision, read_source_bytes, require_same_source, revision_from_bytes, validated_selection,
)
from UI.model.feature_graph import FeatureGraph
from UI.model.external_source_location import (external_source_location_key, remembered_external_source,
                                               review_remembered_source)


def _translate(owner):
    return getattr(getattr(owner, 'shell_language', None), 'text', lambda value: value)


def _current_document(owner):
    return getattr(getattr(owner, 'documents', None), 'current', None)


def _current_path(owner):
    document = _current_document(owner)
    return getattr(document, 'path', None) or getattr(owner, 'document_path', None)


def _linked_source_allowed(owner):
    if project_access(owner).offline is None:
        return True
    owner.report_status(_translate(owner)('Reading or updating linked source files is unavailable in Project Offline Mode.'))
    return False


def _pick_source(owner, title):
    if not _linked_source_allowed(owner):
        return None
    tr = _translate(owner)
    current = _current_path(owner)
    directory = str(Path(current).parent) if current else ''
    path, _ = QtWidgets.QFileDialog.getOpenFileName(
        owner.window, tr(title), directory, tr('FluentCAD model (*.fcad)'))
    return path or None


def _document_context(owner):
    manager = owner.action_manager
    return (_current_document(owner), manager.parametric_graph, manager.current_part)


@dataclass(frozen=True)
class _SourceReview:
    model: tuple
    access: ProjectAccessMode

    @property
    def graph(self):
        return self.model[1]


def _source_review(owner):
    return _SourceReview(_document_context(owner), project_access(owner))


def _review_context_matches(owner, manager, context, prior_data):
    """Check a live review's pinned document without rejecting its own hosted panel."""
    if owner.action_manager is not manager or manager.active_component_occurrence is not None:
        return False
    current = _document_context(owner)
    return (project_access(owner) == context.access
            and all(before is after for before, after in zip(context.model, current, strict=True))
            and (current[1] is None or current[1].to_data() == prior_data))


def _unchanged(owner, context, prior_data):
    return owner._direct_model_allowed() and _review_context_matches(owner, owner.action_manager, context, prior_data)

def _datum_position_options(graph, before=None):
    if graph is None:
        return ()
    from build123d import Plane, Pos, Rotation

    rows = []
    for index, feature in enumerate(graph.features, 1):
        if feature.id == before:
            break
        if feature.kind != 'datum_plane' or feature.suppressed:
            continue
        plane = graph.results.get(feature.id)
        if not isinstance(plane, Plane):
            continue
        try:
            origin, angles = tuple(plane.origin), tuple(plane.location.orientation)
            if (not all(math.isfinite(value) and abs(value) <= 1.e6 for value in origin)
                    or not all(math.isfinite(value) and abs(value) <= 360. for value in angles)):
                continue
            # Verify both authored axes, including a vertical or flipped plane.
            witness = Plane(Pos(*origin) * Rotation(*angles))
            if max((witness.x_dir - plane.x_dir).length, (witness.z_dir - plane.z_dir).length) <= 1.e-9:
                rows.append((index, feature.name, (origin, angles)))
        except (RuntimeError, ValueError, TypeError):
            # An optional datum must not prevent ordinary manual placement.
            continue
    return tuple(rows)


class ExternalPositionDialog(QtWidgets.QDialog):
    """Bounded six numeric offsets around the source design origin."""
    def __init__(self, label, units, offsets, angles, parent=None, *, editing=False, translate=None, datums=()):
        super().__init__(parent)
        self.setProperty('anchorUnderCube', True)
        from UI.model.document_units import LENGTH_UNITS

        tr = translate or (lambda value: value)
        self.factor = LENGTH_UNITS[units]
        self.stage_position = None
        self.clear_position = None
        self.candidate = None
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
                # Preserve exact saved offsets when the visible six-digit
                # spin value is unchanged.
                spin.exact_initial = values[index]
                spin.display_initial = spin.value()
                spin.valueChanged.connect(self.invalidate)
                fields.append(spin)
                form.addRow(tr(caption).format(axis=axis), spin)
        layout.addLayout(form)
        self.datum_choice = self.apply_datum_pose = None
        if datums:
            row = QtWidgets.QHBoxLayout()
            self.datum_choice = QtWidgets.QComboBox(self)
            self.datum_choice.setObjectName('externalPlacementDatumPlane')
            self.datum_choice.setAccessibleName(tr('Datum plane for initial placement'))
            self.datum_choice.addItem(tr('Choose a datum plane'), None)
            for index, name, pose in datums:
                self.datum_choice.addItem(tr('{name} · Timeline {index}').format(name=name, index=index), pose)
            row.addWidget(self.datum_choice, 1)
            self.apply_datum_pose = QtWidgets.QPushButton(tr('Use Plane Pose'))
            self.apply_datum_pose.setObjectName('externalUseDatumPose')
            self.apply_datum_pose.setAutoDefault(False)
            self.apply_datum_pose.setEnabled(False)
            self.apply_datum_pose.setToolTip(tr('Copy the datum pose once. No parametric link will be created.'))
            self.datum_choice.currentIndexChanged.connect(
                lambda: self.apply_datum_pose.setEnabled(self.datum_choice.currentData() is not None))
            self.apply_datum_pose.clicked.connect(self._use_datum_pose)
            row.addWidget(self.apply_datum_pose)
            layout.addLayout(row)
        self.tr = tr
        self.message = QtWidgets.QLabel()
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.preview_button = self.buttons.addButton(tr('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
        self.preview_button.clicked.connect(self.preview_position)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(tr('Apply' if editing else 'Insert'))
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def _use_datum_pose(self):
        pose = self.datum_choice.currentData()
        if pose is None:
            return
        offsets, angles = pose
        for fields, values, factor in ((self.offset_fields, offsets, self.factor), (self.angle_fields, angles, 1.)):
            for spin, value in zip(fields, values, strict=True):
                with QtCore.QSignalBlocker(spin):
                    spin.setValue(value / factor)
                    spin.exact_initial = value
                    spin.display_initial = spin.value()
        self.invalidate()

    def values(self):
        def read(fields, factor):
            return tuple(field.exact_initial if field.value() == field.display_initial else field.value() * factor
                         for field in fields)
        return read(self.offset_fields, self.factor), read(self.angle_fields, 1.)

    def invalidate(self, *_):
        self.candidate = None
        self.message.clear()
        if self.clear_position is not None:
            self.clear_position()

    def _stage(self, show):
        if self.stage_position is None:
            return True
        try:
            self.candidate = self.stage_position(self.values(), show)
            self.message.clear()
            return True
        except (ValueError, RuntimeError) as error:
            self.invalidate()
            self.message.setText(self.tr(str(error)))
            return False

    def preview_position(self, *_):
        self._stage(True)

    def accept(self):
        if self._stage(False):
            super().accept()


def _remove_external_preview(plotter, name):
    if name in plotter.actors:
        plotter.remove_actor(name, render=False)
        plotter.render()


def _draw_external_preview(plotter, name, candidate, key):
    from build123d import Part
    from UI.model.ModelConverter import b123d_to_pro_mesh

    names = candidate.body_names[candidate.latest_solid_id]
    members = external_member_ids(candidate.feature_step(key))
    if not members or any(names.count(identity) != 1 for identity in members):
        raise ValueError('The placed component cannot be isolated for preview.')
    solids = candidate.latest_solid.solids()
    mesh = b123d_to_pro_mesh(Part([solids[names.index(identity)] for identity in members]), .1, .2)
    if not mesh.n_points:
        raise ValueError('The placed component cannot be isolated for preview.')
    plotter.remove_actor(name, render=False)
    actor = plotter.add_mesh(mesh, name=name, opacity=.55, color='#66b8fc',
                            pickable=False, reset_camera=False, render=False)
    actor.UseBoundsOff()
    plotter.render()


def _review_external_position(owner, dialog, context, prior, build):
    """Preview precisely the candidate that Apply will install, without editing the graph."""
    manager = owner.action_manager
    plotter = manager.plotter
    preview = 'external-component-position-preview'
    staged = None
    last_values = None

    def clear():
        _remove_external_preview(plotter, preview)

    def stage(values, show):
        nonlocal staged, last_values
        if not _review_context_matches(owner, manager, context, prior):
            raise ValueError('The assembly changed. Open the external component command again.')
        if last_values != values:
            staged = build(*values)
            last_values = values
        candidate, key = staged
        if show:
            _draw_external_preview(plotter, preview, candidate, key)
        return candidate

    dialog.stage_position, dialog.clear_position = stage, clear
    try:
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
            return None
        if not _unchanged(owner, context, prior):
            raise ValueError('The assembly changed. Open the external component command again.')
        return dialog.candidate
    finally:
        clear()
        dialog.deleteLater()


class _RevisionPreviewDialog(QtWidgets.QDialog):
    def setup_preview(self, layout, tr):
        self.tr = tr
        self.stage_revision = None
        self.clear_revision = None
        self.candidate = None
        self.message = QtWidgets.QLabel()
        self.message.setTextFormat(QtCore.Qt.PlainText)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.preview_button = self.buttons.addButton(tr('Preview'), QtWidgets.QDialogButtonBox.ActionRole)
        self.preview_button.clicked.connect(lambda: self.stage(True))
        self.buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

    def invalidate(self):
        self.candidate = None
        self.message.clear()
        if self.clear_revision is not None:
            self.clear_revision()

    def stage(self, show):
        if self.stage_revision is None:
            return True
        try:
            self.candidate = self.stage_revision(show)
            self.message.clear()
            return True
        except (ValueError, RuntimeError) as error:
            self.invalidate()
            self.message.setText(self.tr(str(error)))
            return False

    def accept(self):
        if self.stage(False):
            super().accept()


class ExternalRevisionDialog(_RevisionPreviewDialog):
    def __init__(self, basename, old_revision, new_revision, count, old_volume, new_volume,
                 units, parent=None, *, translate=None, replacing=False, old_count=None, source_path=None,
                 preserved_count=None, retained_steps=0, retained_offsets=(), retained_midplanes=(),
                 retained_three_point_planes=(), retained_edge_angle_planes=(), retained_path_planes=()):
        super().__init__(parent)
        self.setProperty('anchorUnderCube', True)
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
        if replacing and preserved_count is not None:
            preserved = QtWidgets.QLabel(tr('Retained exact body identities: {count}').format(count=preserved_count))
            preserved.setObjectName('externalReplacementPreservedIdentities')
            preserved.setTextFormat(QtCore.Qt.PlainText)
            preserved.setWordWrap(True)
            layout.addWidget(preserved)
        if replacing and retained_steps:
            timeline = QtWidgets.QLabel(tr('Subsequent Timeline steps retained: {count}').format(count=retained_steps))
            timeline.setObjectName('externalReplacementRetainedSteps')
            timeline.setTextFormat(QtCore.Qt.PlainText)
            timeline.setWordWrap(True)
            layout.addWidget(timeline)
        if replacing and (retained_offsets or retained_midplanes or retained_three_point_planes or retained_edge_angle_planes or retained_path_planes):
            labels = []
            for name, to_object in retained_offsets:
                template = ('Retained offset plane to a reference point: {name}' if to_object
                            else 'Retained offset plane from a model face: {name}')
                labels.append(tr(template).format(name=name))
            labels.extend(tr('Retained midplane between model faces: {name}').format(name=name)
                          for name in retained_midplanes)
            labels.extend(tr('Retained plane through three model vertices: {name}').format(name=name)
                          for name in retained_three_point_planes)
            for name, with_face in retained_edge_angle_planes:
                template = ('Retained angled plane from a model edge and face: {name}' if with_face
                            else 'Retained angled plane from a model edge: {name}')
                labels.append(tr(template).format(name=name))
            labels.extend(tr('Retained plane along a model edge: {name}').format(name=name)
                          for name in retained_path_planes)
            datum_summary = QtWidgets.QLabel('\n'.join(labels))
            datum_summary.setObjectName('externalReplacementRetainedOffsets')
            datum_summary.setTextFormat(QtCore.Qt.PlainText)
            datum_summary.setWordWrap(True)
            layout.addWidget(datum_summary)
        if source_path is not None:
            location = QtWidgets.QLabel(tr('Remembered local source: {path}').format(path=str(source_path)))
            location.setTextFormat(QtCore.Qt.PlainText)
            location.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            location.setWordWrap(True)
            layout.addWidget(location)
        volume = QtWidgets.QLabel(tr('Solid volume: {old} → {new} {units}³').format(
            old=f'{old_volume / unit_volume:.8g}', new=f'{new_volume / unit_volume:.8g}', units=units))
        volume.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(volume)
        note = QtWidgets.QLabel(tr('Only this assembly reference will change. The source file will not be edited.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        self.setup_preview(layout, tr)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(tr('Apply Update'))


class SavedExternalRevisionsDialog(_RevisionPreviewDialog):
    def __init__(self, choices, current, omitted, units, parent=None, *, translate=None):
        super().__init__(parent)
        self.setProperty('anchorUnderCube', True)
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
        self.setup_preview(layout, tr)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(tr('Use Revision'))
        self.table.itemSelectionChanged.connect(self.selection_changed)
        self.selection_changed()

    def selection_changed(self):
        self.invalidate()
        enabled = self.revision() is not None
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(enabled)
        self.preview_button.setEnabled(enabled)

    def revision(self):
        row = self.table.currentRow()
        return self.choices[row] if self.table.selectedItems() and row >= 0 else None


def _review_external_revision(owner, dialog, saved, context, prior, build):
    manager = owner.action_manager
    plotter = manager.plotter
    preview = 'external-component-revision-preview'

    def clear():
        _remove_external_preview(plotter, preview)

    def stage(show):
        if not _review_context_matches(owner, manager, context, prior):
            raise ValueError('The assembly changed. Open the external component command again.')
        candidate = dialog.candidate if dialog.candidate is not None else build()
        if show:
            _draw_external_preview(plotter, preview, candidate, saved.id)
        return candidate

    dialog.stage_revision, dialog.clear_revision = stage, clear
    try:
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted:
            return None
        if not _unchanged(owner, context, prior):
            raise ValueError('The assembly changed. Open the external component command again.')
        return dialog.candidate
    finally:
        clear()
        dialog.deleteLater()


def _selected_revisions(owner, saved, context, prior):
    if not _linked_source_allowed(owner):
        return None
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
        if not _unchanged(owner, context, prior):
            raise ValueError('The assembly changed. Open the external component command again.')
        try:
            revision = read_external_revision(path, current)
        except (OSError, ValueError, RuntimeError):
            omitted += 1
            continue
        if revision.source != saved.parameters['source']:
            omitted += 1
            continue
        choices.setdefault(revision.revision, revision)
    if not _unchanged(owner, context, prior):
        raise ValueError('The assembly changed. Open the external component command again.')
    if not choices:
        raise ValueError('None of the selected files match the reviewed source bodies.')
    dialog = SavedExternalRevisionsDialog(tuple(choices.values()), saved.parameters['revision'], omitted,
                                          owner.action_manager.document_units, owner.window, translate=tr)
    def build():
        if (revision := dialog.revision()) is None:
            raise ValueError('Select a saved external revision.')
        return prepare_chosen_external_revision(context.graph, saved.id, revision)

    return _review_external_revision(owner, dialog, saved, context, prior, build)


def _named_revision(owner, saved, context, prior):
    from UI.main.named_project_versions_dialog import NamedVersionPicker
    from UI.model.external_named_revision import named_external_versions, read_named_external_revision

    tr = _translate(owner)
    path = _pick_source(owner, 'Choose External Source for Local Version History')
    if not path or not _unchanged(owner, context, prior):
        return None
    source, stamp, versions = named_external_versions(path, saved.parameters['basename'], _current_path(owner))
    if not versions:
        raise ValueError('This project has no local named versions.')
    picker = NamedVersionPicker(source, versions, 'External Source Version History',
                                'Choose a named version to preview in this assembly:', tr, owner.window)
    try:
        version = picker.selection if run_viewport_tool(owner, picker) == QtWidgets.QDialog.Accepted else None
    finally:
        picker.deleteLater()
    if version is None:
        return None
    if not _unchanged(owner, context, prior):
        raise ValueError('The assembly changed. Open the external component command again.')
    revision = read_named_external_revision(source, stamp, version, saved.parameters['source'])
    dialog = SavedExternalRevisionsDialog((revision,), saved.parameters['revision'], 0,
                                          owner.action_manager.document_units, owner.window, translate=tr)
    dialog.table.selectRow(0)
    return _review_external_revision(owner, dialog, saved, context, prior, lambda: prepare_chosen_external_revision(
        context.graph, saved.id, revision))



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
    if not _linked_source_allowed(owner):
        return False
    tr = _translate(owner)
    manager = owner.action_manager
    context = _source_review(owner)
    _, graph, part = context.model
    from UI.model.design_intent import HYBRID_DESIGN, feature_design_notice

    if notice := feature_design_notice(getattr(graph, 'design_intent', HYBRID_DESIGN), EXTERNAL_KIND):
        owner.report_status(tr(notice))
        return False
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
                                        owner.window, translate=tr, datums=_datum_position_options(graph))
        baseline = graph if graph is not None else FeatureGraph()
        candidate = _review_external_position(owner, dialog, context, prior,
                                              lambda offsets, angles: prepare_external_insert(
                                                  baseline, revision, offsets, angles))
        if candidate is None:
            return False
        manager.install_parametric_graph(candidate, preserve_camera=True,
                                         initial_undo=baseline if graph is None else None)
        manager.plotter.reset_camera()
        return True
    except (OSError, ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False


def _remember_or_forget_source(owner, command, saved, context, prior):
    settings = getattr(owner, 'settings', None)
    args = saved.parameters
    key = external_source_location_key(args)
    if settings is None or key is None:
        raise ValueError('Local source locations are not available.')
    if command == 'forget_source':
        if remembered_external_source(settings, args) is None:
            return False
        settings.remove(key)
        message = 'Forgot the local source location. The external link was not changed.'
    else:
        path = _pick_source(owner, 'Remember This Local Source on This Computer')
        if not path or not _unchanged(owner, context, prior):
            return False
        chosen = validated_selection(path, _current_path(owner))
        require_same_source(saved, read_external_revision(chosen, _current_path(owner)))
        settings.setValue(key, str(chosen))
        message = 'Remembered the verified local source on this computer.'
    settings.sync()
    if settings.status() != QtCore.QSettings.Status.NoError:
        raise OSError('Could not save your local source locations.')
    owner.report_status(_translate(owner)(message))
    return True


def _open_offline_external_source(owner, saved, context, prior):
    from UI.main.document_tabs import Document
    from UI.model.external_component import _MAX_SOURCE_BYTES
    from UI.model.portable_project import Pin

    documents = owner.documents
    document = context.model[0]
    if document is None:
        raise ValueError('Open the saved offline package before inspecting its pinned source.')
    linked = document.linked_recovery_source
    path, stamp = document.path, document.file_revision
    if linked is None and (not path or stamp is None):
        raise ValueError('Open the saved offline package before inspecting its pinned source.')

    def current():
        return (owner.documents is documents and documents.current is document
                and document.path == path and document.file_revision == stamp and documents.can_switch()
                and document.linked_recovery_source is linked and _unchanged(owner, context, prior))

    if not current():
        return False
    workspace = context.access.workspace(owner)
    pin = Pin(saved.parameters['basename'], saved.parameters['revision'])
    if linked is None:
        payload = workspace.read_pinned_source(path, pin, stamp, maximum=_MAX_SOURCE_BYTES)

        def pin_is_current():
            return workspace.pinned_source_current(payload)
    else:
        from UI.model.offline_linked_recovery import LinkedOfflineRecoveryStore
        from UI.model.offline_recovery import OfflineRecoveryStore

        recovery = OfflineRecoveryStore.open(workspace)
        if recovery is None:
            raise ValueError('No recovery snapshots in the offline folder.')
        backend = LinkedOfflineRecoveryStore(recovery)
        payload = backend.read_pinned_source(linked, pin, maximum=_MAX_SOURCE_BYTES, current=current)

        def pin_is_current():
            return backend.pinned_source_current(linked, payload, current=current)
    revision = revision_from_bytes(pin.name, payload.data)
    require_same_source(saved, revision)
    if revision.revision != saved.parameters['revision']:
        raise ValueError('The active source revision is not pinned in this saved offline package.')
    state = owner.document_state_from_snapshot(payload.snapshot())
    if not current() or not pin_is_current():
        raise ValueError('The assembly or its pinned source changed. Open the source again.')
    tr = _translate(owner)
    copy = Document(title=tr('Offline source copy — {name}').format(name=Path(pin.name).stem),
                    state=state, dirty=True, default_title=False, offline_copy_workspace=workspace)
    if not documents.add(copy, reuse_blank=False):
        return False
    owner.report_status(tr('Opened the exact pinned source as an unsaved copy. The assembly and source files were not changed.'))
    return True


def external_command(owner, occurrence, command):
    # Open uses a different, checked resident-pin route while offline.
    if command not in ('open', 'position', 'break_link', 'forget_source') and not _linked_source_allowed(owner):
        return False
    tr = _translate(owner)
    saved = _lookup(owner, occurrence)
    if saved is None:
        return False
    context = _source_review(owner)
    graph = context.graph
    manager = owner.action_manager
    prior = graph.to_data()
    args = saved.parameters
    try:
        if command == 'open' and context.access.offline is not None:
            return _open_offline_external_source(owner, saved, context, prior)
        if command in ('remember_source', 'forget_source'):
            return _remember_or_forget_source(owner, command, saved, context, prior)
        if command == 'edit_in_place':
            from UI.main.external_edit_in_place import edit_in_place
            return edit_in_place(owner, saved, context, prior)
        if command in ('create_context', 'refresh_context'):
            from UI.main.assembly_context import review_assembly_context
            return review_assembly_context(owner, saved, context, prior, refresh=command == 'refresh_context')
        if command == 'position':
            dialog = ExternalPositionDialog(args['basename'], manager.document_units, args['offset'], args['angles'],
                                            owner.window, editing=True, translate=tr,
                                            datums=_datum_position_options(graph, before=saved.id))
            candidate = _review_external_position(owner, dialog, context, prior, lambda offsets, angles: (
                edit_external_position(graph, saved.id, offsets, angles), saved.id))
            if candidate is None:
                return False
        elif command in ('choose_revision', 'named_revision'):
            review = _named_revision if command == 'named_revision' else _selected_revisions
            candidate = review(owner, saved, context, prior)
            if candidate is None:
                return False
        elif command == 'break_link':
            from UI.main.model_change_review import review_hosted_model_change

            title = 'Break External Link'
            prompt = 'Keep the current geometry as a local component and stop updates from this file?'
            explanation = 'The source file will not change. Undo restores the external link.'
            accepted = review_hosted_model_change(
                owner, identity='breakExternalLinkReview', title=title, prompt=prompt,
                explanation=explanation, action='Break Link', project_review=True)
            if accepted is None:
                box = QtWidgets.QMessageBox(owner.window)
                box.setWindowTitle(tr(title))
                box.setTextFormat(QtCore.Qt.PlainText)
                box.setText(tr(prompt))
                box.setInformativeText(tr(explanation))
                box.setStandardButtons(QtWidgets.QMessageBox.Ok | QtWidgets.QMessageBox.Cancel)
                box.setDefaultButton(QtWidgets.QMessageBox.Cancel)
                box.button(QtWidgets.QMessageBox.Ok).setText(tr('Break Link'))
                accepted = box.exec() == QtWidgets.QMessageBox.Ok
            if not accepted:
                return False
            if not _unchanged(owner, context, prior):
                raise ValueError('The assembly changed. Open the external component command again.')
            candidate = prepare_external_break_link(graph, saved.id)
        elif command in ('open', 'update', 'replace', 'get_latest'):
            remembered = command == 'get_latest'
            if remembered:
                chosen = review_remembered_source(getattr(owner, 'settings', None), args, _current_path(owner))
                if not _unchanged(owner, context, prior):
                    return False
            else:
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
            suffix = ()
            if replacing:
                after = 1 + next(index for index, step in enumerate(graph.features) if step.id == saved.id)
                suffix = graph.features[after:]
            retained_offsets, retained_midplanes, retained_three_point_planes = [], [], []
            retained_edge_angle_planes, retained_path_planes = [], []
            for step in suffix:
                method = step.parameters.get('method')
                refs = step.parameters.get('references')
                if (step.kind != 'datum_plane' or step.suppressed or candidate.feature_step(step.id) != step
                        or not isinstance(candidate.results.get(step.id), cad.Plane)
                        or not isinstance(refs, list) or not refs
                        or not all(isinstance(ref, dict) for ref in refs)):
                    continue
                if method in ('offset', OFFSET_TO_OBJECT) and refs[0].get('kind') == 'face':
                    retained_offsets.append((step.name, method == OFFSET_TO_OBJECT))
                if method == 'midplane' and len(refs) == 2 and all(r.get('kind') == 'face' for r in refs):
                    retained_midplanes.append(step.name)
                if method == 'three_points' and len(refs) == 3 and all(r.get('kind') == 'vertex' for r in refs):
                    retained_three_point_planes.append(step.name)
                if method == ANGLE_PLANE and refs[0].get('kind') == 'edge':
                    retained_edge_angle_planes.append((step.name, len(refs) == 2))
                if method == 'plane_along_path' and [r.get('kind') for r in refs] == ['edge','vertex']:
                    retained_path_planes.append(step.name)
            dialog = ExternalRevisionDialog(revision.basename, args['revision'], revision.revision,
                                            len(revision.members), volume, revision.volume, manager.document_units,
                                            owner.window, translate=tr, replacing=replacing,
                                            old_count=len(args['members']), source_path=chosen if remembered else None,
                                            preserved_count=(len(set(external_member_ids(saved)).intersection(
                                                external_member_ids(candidate.feature_step(saved.id))))
                                                if replacing else None), retained_steps=len(suffix),
                                            retained_offsets=retained_offsets, retained_midplanes=retained_midplanes,
                                            retained_three_point_planes=retained_three_point_planes,
                                            retained_edge_angle_planes=retained_edge_angle_planes,
                                            retained_path_planes=retained_path_planes)
            reviewed = _review_external_revision(owner, dialog, saved, context, prior, lambda: candidate)
            if reviewed is None:
                return False
            if remembered:
                if not _unchanged(owner, context, prior):
                    raise ValueError('The assembly changed. Open the external component command again.')
                latest_path = review_remembered_source(owner.settings, args, _current_path(owner))
                if (latest_path != chosen
                        or sha256(read_source_bytes(latest_path)).hexdigest() != revision.revision):
                    raise ValueError('The remembered source changed during review. Run Get Latest again.')
            candidate = reviewed
        else:
            return False
        if candidate is not graph:
            if not _unchanged(owner, context, prior):
                raise ValueError('The assembly changed. Open the external component command again.')
            if manager.install_parametric_graph(candidate, preserve_camera=True) is False:
                return False
        return True
    except (OSError, ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
