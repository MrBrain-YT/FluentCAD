"""Native preview of a reviewed external source edit in the assembly viewport."""

from pathlib import Path

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.panel_inputs import run_viewport_tool
from UI.model.ModelConverter import b123d_to_pro_mesh
from UI.model.document_units import LENGTH_UNITS
from UI.model.external_edit_in_place import begin_external_edit, save_reviewed_source


class AssemblyContextPreview:
    """Hold no graph or durable visibility changes; restore the original actor."""
    def __init__(self, owner, body_index):
        self.plotter = owner.action_manager.plotter
        self.actor = self.plotter.actors.get('main_part')
        self.preview = 'external-in-place-preview'
        self.ghost = 'external-in-place-context'
        if self.actor is None or not self.actor.GetVisibility():
            raise ValueError('Show the external body in the assembly before editing it in place.')
        mesh = pv.wrap(self.actor.GetMapper().GetInput())
        face_ids = np.asarray(mesh.cell_data.get('face_id', ()))
        target_faces = set(owner.action_manager.solid_body_face_ids(body_index))
        for other_index in range(len(owner.action_manager.current_part.solids())):
            if other_index != body_index:
                target_faces.difference_update(owner.action_manager.solid_body_face_ids(other_index))
        if not target_faces or len(face_ids) != mesh.n_cells:
            raise ValueError('The external body could not be isolated in the assembly view.')
        selected = np.isin(face_ids, tuple(target_faces))
        if not np.any(selected):
            raise ValueError('Show the external body in the assembly before editing it in place.')
        self.visibility = self.actor.GetVisibility()
        manager = owner.action_manager
        overlays = (*manager.shared_selection_geometry().values(),
                    *manager.project_selection.component_actors.values(), manager.hover_actor)
        self.overlays = [(actor, actor.GetVisibility()) for actor in overlays if actor is not None]
        self.context_mesh = mesh.extract_cells(np.flatnonzero(~selected)).extract_surface(
            algorithm='dataset_surface') if np.any(~selected) else None
        self.started = False

    def start(self, body):
        self.started = True
        if self.context_mesh is not None:
            self.plotter.add_mesh(self.context_mesh, color='#8c9ba9', name=self.ghost, opacity=.30,
                                  pickable=False, reset_camera=False, render=False)
        self.actor.SetVisibility(False)
        for actor, _ in self.overlays:
            actor.SetVisibility(False)
        self.show(body)

    def show(self, body):
        self.plotter.remove_actor(self.preview, render=False)
        self.plotter.add_mesh(b123d_to_pro_mesh(body), color='#62b2ff', name=self.preview,
                              pickable=False, reset_camera=False, render=False)
        self.plotter.render()

    def set_context_visible(self, visible):
        if self.started and (actor := self.plotter.actors.get(self.ghost)) is not None:
            actor.SetVisibility(visible)
            self.plotter.render()

    def restore(self):
        if self.started:
            self.started = False
            self.plotter.remove_actor(self.preview, render=False)
            self.plotter.remove_actor(self.ghost, render=False)
            self.actor.SetVisibility(self.visibility)
            for actor, visible in self.overlays:
                actor.SetVisibility(visible)
            self.plotter.render()


class ExternalInPlaceDialog(QtWidgets.QDialog):
    def __init__(self, edit, body_index, preview, owner_window, tr, *, intact=None):
        super().__init__(owner_window)
        self.edit, self.body_index, self.preview, self.tr = edit, body_index, preview, tr
        self.intact = intact or (lambda: True)
        self.candidate = None
        self.setObjectName('externalEditInPlace')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(tr('Edit External Component in Place'))
        layout = QtWidgets.QVBoxLayout(self)
        path = QtWidgets.QLabel(tr('Save changes to this source file: {path}').format(path=str(edit.path)))
        path.setTextFormat(QtCore.Qt.PlainText)
        path.setWordWrap(True)
        path.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        layout.addWidget(path)
        self.factor = LENGTH_UNITS[edit.units]
        self.old = tr('Original: {size} {units}').format(
            size=' × '.join(f'{item / self.factor:.8g}' for item in edit.dimensions), units=edit.units)
        layout.addWidget(QtWidgets.QLabel(self.old))
        guards = []
        if edit.recipe.sketch_id is not None:
            guards.append(tr('The original sketch and extrusion direction are kept.'))
        if edit.recipe.protected_datums:
            guards.append(tr('Saved assembly context references are kept and are not refreshed by this edit.'))
        if guards:
            guard_note = QtWidgets.QLabel(' '.join(guards))
            guard_note.setWordWrap(True)
            layout.addWidget(guard_note)
        form = QtWidgets.QFormLayout()
        self.inputs = []
        for index, (caption, value) in enumerate(zip(edit.fields, edit.dimensions, strict=True)):
            spin = QtWidgets.QDoubleSpinBox(self)
            spin.setObjectName(f'externalSourceDimension{index}')
            spin.setDecimals(10)
            spin.setRange(0., 100000. / self.factor + 1.e-8)
            spin.setValue(value / self.factor)
            spin.setSuffix(' ' + edit.units)
            self.inputs.append(spin)
            form.addRow(tr(caption), spin)
        layout.addLayout(form)
        self.show_context = QtWidgets.QCheckBox(tr('Show surrounding assembly'))
        self.show_context.setObjectName('externalInPlaceShowContext')
        self.show_context.setChecked(True)
        self.show_context.setVisible(preview.context_mesh is not None)
        self.show_context.toggled.connect(preview.set_context_visible)
        layout.addWidget(self.show_context)
        self.message = QtWidgets.QLabel()
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.message)
        note = QtWidgets.QLabel(tr('Assembly Undo restores the pinned revision, not the saved source file.'))
        note.setWordWrap(True)
        layout.addWidget(note)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        self.save = buttons.button(QtWidgets.QDialogButtonBox.Save)
        self.save.setText(tr('Save Source and Update Assembly'))
        self.save.setAutoDefault(False)
        self.save.setEnabled(False)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.timer = QtCore.QTimer(self, interval=180, singleShot=True)
        self.timer.timeout.connect(self._preview)
        for spin in self.inputs:
            spin.valueChanged.connect(self._schedule_preview)

    def _schedule_preview(self):
        self.candidate = None
        self.save.setEnabled(False)
        self.timer.start()

    def _restore_source_preview(self):
        self.preview.show(self.edit.parent_graph.latest_solid.solids()[self.body_index])

    def _preview(self):
        if not self.intact():
            self.candidate = None
            self.save.setEnabled(False)
            self.message.setText(self.tr('The assembly changed. Open the external component command again.'))
            self.preview.restore()
            return
        try:
            values = tuple(spin.value() * self.factor for spin in self.inputs)
            # Controls have finite display precision; untouched boxes keep
            # their exact source value rather than altering another dimension.
            values = tuple(old if abs(value - old) <= self.factor * 5.01e-11 else value
                           for value, old in zip(values, self.edit.dimensions, strict=True))
            self.candidate = self.edit.stage(values)
            if self.candidate is None:
                self._restore_source_preview()
                self.message.clear()
                return
            self.preview.show(self.candidate.graph.latest_solid.solids()[self.body_index])
            self.message.setText(self.tr('Preview source volume: {volume} {units}³').format(
                volume=f'{self.candidate.revision.volume / self.factor**3:.8g}', units=self.edit.units))
            self.save.setEnabled(True)
        except (OSError, RuntimeError, ValueError) as exc:
            self.candidate = None
            self.save.setEnabled(False)
            self.message.setText(self.tr(str(exc)))
            self._restore_source_preview()

    def done(self, result):
        self.timer.stop()
        super().done(result)


def _require_source_closed(owner, path):
    panel = getattr(owner, 'data_panel', None)
    if panel is not None and getattr(panel, 'is_shared_original', lambda _: False)(path) is True:
        raise ValueError('Save a local copy before editing a shared source.')
    # Reject even a clean open tab: replacing its file would leave that tab
    # stale and allow it to overwrite the in-place edit later.
    for document in getattr(getattr(owner, 'documents', None), 'documents', ()):
        value = getattr(document, 'path', None)
        if value and (Path(value).resolve() == path or Path(value).exists() and path.samefile(value)):
            raise ValueError('Close the source document tab before editing it in the assembly.')


def edit_in_place(owner, saved, context, prior):
    from UI.main.external_component_commands import (
        _current_path, _pick_source, _review_context_matches, _translate, _unchanged,
    )

    manager = owner.action_manager
    tr = _translate(owner)
    if context[1].latest_solid_id != saved.id or context[1].features[-1].id != saved.id:
        raise ValueError('Edit in Place requires the last active external step with no later Timeline steps.')
    path = _pick_source(owner, 'Choose the Exact Pinned Source for Edit in Place')
    if not path:
        return False
    if not _unchanged(owner, context, prior):
        raise ValueError('The assembly changed. Open the external component command again.')
    edit = begin_external_edit(context[1], saved.id, path, _current_path(owner))
    _require_source_closed(owner, edit.path)
    occurrence = saved.parameters['occurrence']
    indices = manager.project_selection.component_index()[1].get(occurrence, ())
    if len(indices) != 1:
        raise ValueError('The pinned source must have exactly one reviewed assembly body.')
    index = next(iter(indices))
    preview = AssemblyContextPreview(owner, index)
    dialog = ExternalInPlaceDialog(edit, index, preview, owner.window, tr,
                                   intact=lambda: _review_context_matches(owner, manager, context, prior))
    try:
        preview.start(manager.current_part.solids()[index])
        if run_viewport_tool(owner, dialog) != QtWidgets.QDialog.Accepted or dialog.candidate is None:
            return False
        candidate = dialog.candidate
    finally:
        preview.restore()
        dialog.deleteLater()
    if not _unchanged(owner, context, prior):
        raise ValueError('The assembly changed. Open the external component command again.')
    _require_source_closed(owner, edit.path)
    save_reviewed_source(edit, candidate)
    try:
        manager.install_parametric_graph(candidate.graph, preserve_camera=True)
        if manager.parametric_graph is not candidate.graph or manager.current_part is not candidate.graph.latest_solid:
            raise RuntimeError('The assembly did not install the staged revision.')
    except Exception:
        # This boundary is after the disk commit. Do not overwrite the source
        # again or describe a possibly partial assembly install as success.
        owner.report_status(tr('The source was saved, but the assembly update did not finish. '
                               'Review the assembly and use Update from File if it still shows the old revision.'))
        return False
    owner.report_status(tr('Saved the source and updated this assembly reference.'))
    return True
