"""Native preview of a reviewed external source edit in the assembly viewport."""

from pathlib import Path

import build123d as cad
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
        self.reference_curves = 'external-in-place-reference-curves'
        self.reference_points = 'external-in-place-reference-points'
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

    def show_references(self, geometries=()):
        if not self.started or (not geometries and not any(
                marker in self.plotter.actors for marker in (self.reference_curves,self.reference_points))):
            return
        self.plotter.remove_actor(self.reference_curves, render=False)
        self.plotter.remove_actor(self.reference_points, render=False)
        lines, points = [], []
        extent = min(50., max(2., self.context_mesh.length*.06)) if self.context_mesh is not None else 8.
        for value in geometries:
            if isinstance(value,cad.Plane):
                corners = [value.origin + extent*(u*value.x_dir + v*value.y_dir)
                           for u,v in ((-1,-1),(1,-1),(1,1),(-1,1),(-1,-1))]
                lines.append(corners)
            elif isinstance(value,cad.Axis):
                lines.append([value.position + extent*sign*value.direction for sign in (-1,1)])
            elif isinstance(value,cad.Edge):
                count = 2 if value.geom_type == cad.GeomType.LINE else 49
                lines.append([value.position_at(t/(count-1)) for t in range(count)])
            else:
                points.append(tuple(value))
        if lines:
            vertices, indices = [], []
            for line in lines:
                offset = len(vertices)
                vertices.extend(map(tuple,line))
                indices.extend((len(line), *range(offset,offset+len(line))))
            mesh = pv.PolyData(np.asarray(vertices),lines=np.asarray(indices))
            self.plotter.add_mesh(mesh, name=self.reference_curves, color='#ffd166', line_width=4,
                                  pickable=False, reset_camera=False, render=False)
        if points:
            self.plotter.add_mesh(pv.PolyData(np.asarray(points)), name=self.reference_points, color='#ffd166',
                                  point_size=12, render_points_as_spheres=True, pickable=False,
                                  reset_camera=False, render=False)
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
            self.plotter.remove_actor(self.reference_curves, render=False)
            self.plotter.remove_actor(self.reference_points, render=False)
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
        bindings = edit.recipe.dimension_bindings
        if any(bindings):
            guards.append(tr('Named dimensions update their source parameters without removing the links.'))
        self.refresh_reference_mode = bool(edit.recipe.protected_datums)
        self.references = (edit.refresh_context_references() if self.refresh_reference_mode
                           else edit.available_context_references())
        if self.refresh_reference_mode:
            guards.append(tr('Stored references stay unchanged unless you choose to refresh them with this edit.')
                          if self.references else tr('A stored assembly reference is missing. The existing source geometry is kept.'))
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
            label = tr(caption)
            if bindings and bindings[index] is not None:
                label = tr('{dimension} · parameter {name}').format(dimension=label,name=bindings[index].name)
            form.addRow(label, spin)
        layout.addLayout(form)
        self.reference_list = None
        if self.references:
            from UI.main.assembly_context import context_reference_caption

            self.reference_list = QtWidgets.QListWidget(self)
            self.reference_list.setObjectName('externalInPlaceReferenceObjects')
            self.reference_list.setAccessibleName(tr('Reference Objects'))
            self.reference_list.setMaximumHeight(112)
            title = 'Refresh stored Reference Objects' if self.refresh_reference_mode else 'Reference Objects'
            self.reference_group = QtWidgets.QGroupBox(tr(title),self)
            self.reference_group.setCheckable(True)
            self.reference_group.setChecked(False)
            self.reference_group.setToolTip(tr('References are frozen when saved. Use Refresh Assembly Context to update them.'))
            references_layout = QtWidgets.QVBoxLayout(self.reference_group)
            references_layout.addWidget(self.reference_list)
            for key,(name,geometry) in self.references.items():
                item = QtWidgets.QListWidgetItem(context_reference_caption(name,geometry,tr),self.reference_list)
                item.setData(QtCore.Qt.ItemDataRole.UserRole,key)
                if not self.refresh_reference_mode:
                    item.setCheckState(QtCore.Qt.CheckState.Unchecked)
            instruction = ('Refresh the same reference objects without adding or replacing them.'
                           if self.refresh_reference_mode else 'Choose up to eight assembly references to save with this edit.')
            note = QtWidgets.QLabel(tr(instruction))
            note.setWordWrap(True)
            references_layout.addWidget(note)
            self.reference_list.hide()
            note.hide()
            self.reference_group.toggled.connect(self.reference_list.setVisible)
            self.reference_group.toggled.connect(note.setVisible)
            layout.addWidget(self.reference_group)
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
        if self.reference_list is not None:
            self.reference_group.toggled.connect(self._schedule_preview)
            self.reference_list.itemChanged.connect(self._schedule_preview)

    def _chosen_references(self):
        if self.reference_list is None or not self.reference_group.isChecked():
            return ()
        if self.refresh_reference_mode:
            return tuple(self.references)
        return tuple(item.data(QtCore.Qt.ItemDataRole.UserRole)
                     for row in range(self.reference_list.count())
                     if (item := self.reference_list.item(row)).checkState() == QtCore.Qt.CheckState.Checked)

    def _schedule_preview(self):
        self.candidate = None
        self.save.setEnabled(False)
        self.preview.show_references()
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
            references = self._chosen_references()
            refresh = bool(references and self.refresh_reference_mode)
            self.candidate = self.edit.stage(values,anchors=() if refresh else references,refresh_context=refresh)
            if self.candidate is None:
                self._restore_source_preview()
                self.message.setText(self.tr('The assembly context references are already up to date.') if refresh else '')
                return
            self.preview.show(self.candidate.graph.latest_solid.solids()[self.body_index])
            message = self.tr('Preview source volume: {volume} {units}³').format(
                volume=f'{self.candidate.revision.volume / self.factor**3:.8g}', units=self.edit.units)
            if self.candidate.reference_ids:
                self.preview.show_references([self.references[key][1] for key in references])
                notice = ('References ready to refresh with this edit: {count}' if self.candidate.refreshed_context else
                          'References ready to save with this edit: {count}')
                message += '\n' + self.tr(notice).format(count=len(references))
            self.message.setText(message)
            self.save.setEnabled(True)
        except (OSError, RuntimeError, ValueError) as exc:
            self.candidate = None
            self.save.setEnabled(False)
            self.message.setText(self.tr(str(exc)))
            self.preview.show_references()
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
        _current_path, _linked_source_allowed, _pick_source, _review_context_matches, _translate, _unchanged,
    )

    if not _linked_source_allowed(owner):
        return False

    manager = owner.action_manager
    tr = _translate(owner)
    if context.graph.latest_solid_id != saved.id or context.graph.features[-1].id != saved.id:
        raise ValueError('Edit in Place requires the last active external step with no later Timeline steps.')
    path = _pick_source(owner, 'Choose the Exact Pinned Source for Edit in Place')
    if not path:
        return False
    if not _unchanged(owner, context, prior):
        raise ValueError('The assembly changed. Open the external component command again.')
    edit = begin_external_edit(context.graph, saved.id, path, _current_path(owner))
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
    message = ('Saved the source, refreshed its Reference Objects and updated the assembly.'
               if candidate.refreshed_context else 'Saved the source with the selected Reference Objects and updated the assembly.'
               if candidate.reference_ids else 'Saved the source and updated this assembly reference.')
    owner.report_status(tr(message))
    return True
