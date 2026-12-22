"""Review a native face region in the viewport before selecting it."""
from PySide6 import QtCore, QtWidgets

from UI.main.operation_fields import SelectionInput, clear_selection_button, preview_checkbox
from UI.model.seed_boundary import native_boundary_wire, solid_region, solid_region_to_faces


_CHANGED = 'The visible solid changed before applying the selection.'
_PICK_SEED = 'Pick a visible face of the solid to seed the region.'
_PICK_EDGES = 'Pick boundary edges on the seed solid. Click a selected edge to remove it.'
_PICK_LOOP = 'Pick an edge of a closed face contour. Click the contour again to remove it.'
_PICK_FACES = 'Pick boundary faces on the seed solid. These faces stop the region and are excluded.'


class SeedBoundaryDialog(QtWidgets.QDialog):
    def __init__(self, owner, actor, seed, edges, translate):
        super().__init__(owner.window)
        self.owner = owner
        self.manager = owner.action_manager
        self.part = self.manager.current_part
        self.graph = self.manager.parametric_graph
        self.document = getattr(getattr(owner, 'documents', None), 'current', None)
        self.actor, self.input = actor, actor.mapper.GetInput()
        self.topology = self.manager._cached_solid_topology()
        self.manager._cache_body_topology()
        self.native_edges = self.manager._body_edges
        self.t = translate
        self.seed, self.edges = seed, set(edges)
        self.barriers=set()
        self.derived_edges=frozenset()
        self.saved_seed = seed
        self.saved_edges = frozenset(edges)
        self.pick = 'seed' if seed is None else 'edges' if not edges else None
        self.matches = frozenset()
        self.accepted_seed = None
        self.accepted_faces = frozenset()
        self.result_preview = None
        self.input_actors = []
        self.setWindowTitle(self.t('Seed and Boundary'))
        self.setObjectName('seedBoundaryDialog')
        self.setProperty('anchorUnderCube', True)
        self.setProperty('cancelPickBeforeClose', True)
        layout = QtWidgets.QVBoxLayout(self)
        self.message = QtWidgets.QLabel(self)
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.message)
        form = QtWidgets.QFormLayout()
        self.seed_input = self._field('Seed face', 'seed', self.clear_seed)
        self.boundary_input = self._field('Boundary edges', 'edges', self.clear_edges)
        form.addRow(self.t('Seed face'), self.seed_input)
        self.boundary_kind=QtWidgets.QComboBox(self)
        self.boundary_kind.setObjectName('seed-boundary-kind')
        self.boundary_kind.addItem(self.t('Boundary edges'),'edges')
        self.boundary_kind.addItem(self.t('Boundary faces'),'faces')
        self.boundary_kind.currentIndexChanged.connect(self._switch_kind)
        form.addRow(self.t('Boundary type'),self.boundary_kind)
        form.addRow(self.t('Boundary'), self.boundary_input)
        layout.addLayout(form)

        self.loop = QtWidgets.QCheckBox(self.t('Pick entire face contour'), self)
        self.loop.setObjectName('seed-boundary-pick-contour')
        self.loop.setToolTip(self.t('Toggle one closed contour of the face that owns the picked edge.'))
        self.loop.toggled.connect(lambda _: self.refresh())
        layout.addWidget(self.loop)
        self.edge_list = QtWidgets.QListWidget(self)
        self.edge_list.setObjectName('seed-boundary-edge-list')
        self.edge_list.setMaximumHeight(108)
        self.edge_list.setAccessibleName(self.t('Boundary edges'))
        self.edge_list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.edge_list.itemSelectionChanged.connect(lambda: self._update_remove())
        edge_layout = QtWidgets.QHBoxLayout()
        edge_layout.addWidget(self.edge_list, 1)
        self.remove_rows = clear_selection_button(self, self.t, 'Highlighted boundary rows', self._remove_edges)
        self.remove_rows.setObjectName('seed-boundary-remove-rows')
        edge_layout.addWidget(self.remove_rows, 0, QtCore.Qt.AlignTop)
        layout.addLayout(edge_layout)
        self.show_preview = preview_checkbox(self, self.t, self.refresh)
        layout.addWidget(self.show_preview)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.ok.setText(self.t('Select Faces'))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.refresh()

    def _field(self, label, mode, clear):
        name = self.t(label)
        field = SelectionInput(name, lambda _checked=False: self.toggle_pick(mode), clear)
        field.setObjectName(f'seed-boundary-{mode}-input')
        caption = self.t('Clear {field}').format(field=name)
        field.clear_button.setAccessibleName(caption)
        field.clear_button.setToolTip(caption)
        return field

    def current(self):
        manager = self.manager
        return (self.owner.action_manager is manager and manager.current_part is self.part
                and manager.parametric_graph is self.graph
                and getattr(getattr(self.owner, 'documents', None), 'current', None) is self.document
                and manager.plotter.actors.get('main_part') is self.actor and self.actor.GetVisibility()
                and self.actor.GetPickable() and self.actor.mapper.GetInput() == self.input
                and manager._cached_solid_topology() is self.topology
                and manager._body_edges is self.native_edges)

    def _boundary_selection(self):
        return self.barriers if self.boundary_kind.currentData()=='faces' else self.edges

    def _switch_kind(self):
        if self.pick!='seed':
            self.pick='edges' if not self._boundary_selection() else None
        self.refresh()

    def toggle_pick(self, role):
        self.pick = None if self.pick == role else role
        self.refresh()

    def cancel_geometry_pick(self):
        if self.pick is None:
            return False
        self.pick = None
        self.refresh()
        return True

    def clear_seed(self):
        self.seed = None
        if self.pick == 'seed':
            self.pick = None
        self.refresh()

    def clear_edges(self):
        self._boundary_selection().clear()
        if self.pick == 'edges':
            self.pick = None
        self.refresh()

    def _update_remove(self):
        self.remove_rows.setEnabled(bool(self.edge_list.selectedItems()))

    def _remove_edges(self):
        self._boundary_selection().difference_update(item.data(QtCore.Qt.UserRole) for item in self.edge_list.selectedItems())
        self.refresh()

    def _sync_fields(self):
        selected = {row.data(QtCore.Qt.UserRole) for row in self.edge_list.selectedItems()}
        faces=self.boundary_kind.currentData()=='faces'
        boundary=self._boundary_selection()
        label='Boundary face {number}' if faces else 'Boundary edge {number}'
        field=self.t('Boundary faces' if faces else 'Boundary edges')
        self.edge_list.setAccessibleName(field)
        self.boundary_input.clear_button.setAccessibleName(self.t('Clear {field}').format(field=field))
        self.boundary_input.clear_button.setToolTip(self.t('Clear {field}').format(field=field))
        with QtCore.QSignalBlocker(self.edge_list):
            self.edge_list.clear()
            for index in sorted(boundary):
                row = QtWidgets.QListWidgetItem(self.t(label).format(number=index + 1), self.edge_list)
                row.setData(QtCore.Qt.UserRole, index)
                row.setSelected(index in selected)
        self._update_remove()
        seed = (self.t('Face {number} selected').format(number=self.seed + 1) if self.seed is not None
                else self.t('Select Seed Face'))
        count_label='{count} boundary face(s) selected' if faces else '{count} boundary edge(s) selected'
        select_label='Select Boundary Faces' if faces else 'Select Boundary Edges'
        edges=self.t(count_label).format(count=len(boundary)) if boundary else self.t(select_label)
        self.seed_input.set_selection(seed, self.seed is not None, picking=self.pick == 'seed')
        self.boundary_input.set_selection(edges,bool(boundary),picking=self.pick=='edges')
        self.loop.setVisible(not faces)
        self.loop.setEnabled(self.seed is not None and not faces)

    def _draw(self, visible):
        manager = self.manager
        if self.seed in visible and self.seed != self.saved_seed:
            mesh = manager._face_mesh({self.seed}, self.actor)
            self.input_actors.append(manager._highlight_geometry(mesh, '#ffc24c', opacity=.52))
        if self.boundary_kind.currentData()=='faces':
            if shown:=self.barriers & visible:
                mesh=manager._face_mesh(shown,self.actor)
                self.input_actors.append(manager._highlight_geometry(mesh,'#f2b638',opacity=.5))
            for index in self.derived_edges:
                self.input_actors.append(manager._highlight_geometry(manager._edge_mesh(index),'#f2b638',width=3.))
        else:
            for index in self.edges - self.saved_edges:
                self.input_actors.append(manager._highlight_geometry(manager._edge_mesh(index), '#f2b638', width=4.))
        if self.show_preview.isChecked() and self.matches:
            mesh = manager._face_mesh(self.matches, self.actor)
            self.result_preview = manager._highlight_geometry(mesh, '#21b38e', opacity=.48)

    def refresh(self):
        self.clear_preview(render=False)
        self._sync_fields()
        self.matches = frozenset()
        self.derived_edges=frozenset()
        self.ok.setEnabled(False)
        manager = self.manager
        if not self.current():
            self.message.setText(self.t(_CHANGED))
            manager.plotter.render()
            return False
        visible = manager._face_cache.present_faces(self.actor.mapper.dataset)
        if self.seed is None:
            self.message.setText(self.t(_PICK_SEED))
        elif not self._boundary_selection():
            prompt=_PICK_FACES if self.boundary_kind.currentData()=='faces' else _PICK_LOOP if self.loop.isChecked() else _PICK_EDGES
            self.message.setText(self.t(prompt))
        else:
            try:
                if self.boundary_kind.currentData()=='faces':
                    reached,self.derived_edges=solid_region_to_faces(manager,self.seed,self.barriers,visible)
                    self.matches=frozenset(reached)
                else:
                    self.matches = frozenset(solid_region(manager, self.seed, self.edges, visible))
                self.message.setText(self.summary())
                self.ok.setEnabled(True)
            except ValueError as exc:
                self.message.setText(self.t(str(exc)))
        self._draw(visible)
        manager.plotter.render()
        return bool(self.matches)

    def summary(self):
        return self.t('Faces inside boundary: {count}').format(count=len(self.matches))

    def clear_preview(self, *, render=True):
        renderer = self.manager.highlight_renderer
        for actor in self.input_actors:
            renderer.RemoveActor(actor)
        self.input_actors.clear()
        if self.result_preview is not None:
            renderer.RemoveActor(self.result_preview)
            self.result_preview = None
        if render:
            self.manager.plotter.render()

    def scene_click(self):
        if self.pick is None:
            return
        if not self.current():
            self.refresh()
            return
        manager = self.manager
        face, _ = manager._get_face_under_mouse(self.actor)
        if not 0 <= face < len(self.topology[1]):
            return
        index = int(self.topology[1][face])
        if index < 0:
            self.message.setText(self.t('The seed must belong to exactly one solid body.'))
            return
        if self.pick == 'seed':
            self.seed = face
            self.pick = 'edges' if not self._boundary_selection() else None
            self.refresh()
            return
        if self.seed is None:
            self.pick = 'seed'
            self.refresh()
            return
        if index != int(self.topology[1][self.seed]):
            self.message.setText(self.t('Pick a boundary face on the seed solid.' if self.boundary_kind.currentData()=='faces' else 'Pick a boundary edge on the seed solid.'))
            return
        if self.boundary_kind.currentData()=='faces':
            if face==self.seed:
                self.message.setText(self.t('The seed cannot also be a boundary face.'))
                return
            if face in self.barriers:
                self.barriers.remove(face)
            else:
                self.barriers.add(face)
            self.refresh()
            return
        edge_id = manager._edge_on_face(face)
        if edge_id is None:
            self.message.setText(self.t('Click closer to an edge.'))
            return
        try:
            if self.loop.isChecked():
                touched = native_boundary_wire(manager._body_faces[face], manager._edge_ids, edge_id)
                incidence = manager._seed_boundary_cache.for_body(
                    self.topology, index, manager._body_faces, manager._edge_ids)
                if any(len(incidence.incident_faces.get(edge, ())) != 2 for edge in touched):
                    raise ValueError('Each boundary edge must join two faces of the seed body.')
            else:
                touched = {edge_id}
        except ValueError as exc:
            self.message.setText(self.t(str(exc)))
            return
        if touched <= self.edges:
            self.edges.difference_update(touched)
        else:
            self.edges.update(touched)
        self.refresh()

    def accept(self):
        if self.refresh():
            self.accepted_seed = self.seed
            self.accepted_faces = self.matches
            super().accept()


def select_seed_boundary(owner):
    manager = owner.action_manager
    if not owner._direct_model_allowed() or not manager.scene_selection_enabled() or manager.operation_scene_click is not None:
        return False
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    browser = getattr(owner, 'model_browser', None)
    if getattr(owner, 'surface_body_scene', None) is not None and hasattr(browser, 'selected_object_keys'):
        keys = browser.selected_object_keys()
        shells = [identity for kind, identity in keys if kind == 'surface_body']
        if shells:
            if len(shells) != 1 or len(keys) != 1:
                owner.report_status(translate('Select just one open shell before picking its region.'))
                return False
            from UI.main.shell_face_region import select_shell_region
            return select_shell_region(owner, shells[0])
    actor = manager.plotter.actors.get('main_part')
    if actor is None or not actor.GetVisibility() or not actor.GetPickable() or manager.current_part is None:
        owner.report_status(translate('Show a solid body before using Seed and Boundary.'))
        return False
    seed = next(iter(manager.selected_face_ids)) if len(manager.selected_face_ids) == 1 else None
    edges = frozenset(manager.selected_edge_indices)
    if seed is not None and edges:
        try:
            solid_region(manager, seed, edges, manager._face_cache.present_faces(actor.mapper.dataset))
        except ValueError as exc:
            owner.report_status(translate(str(exc)))
            return False
    dialog = SeedBoundaryDialog(owner, actor, seed, edges, translate)
    callback = dialog.scene_click
    manager.interaction_locked = True
    manager.operation_scene_click = callback
    manager.clear_scene_hover()
    try:
        confirmed = owner.panel_inputs.exec_dialog(dialog) == QtWidgets.QDialog.Accepted
        if confirmed and not dialog.current():
            owner.report_status(translate(_CHANGED))
            return False
        # The real panel records the accepted snapshot after reviewing live
        # IDs. Embedded hosts may return an accept result directly.
        matches = dialog.accepted_faces or dialog.matches
        seed = dialog.accepted_seed if dialog.accepted_faces else dialog.seed
        summary = dialog.summary()
    finally:
        if manager.operation_scene_click is callback:
            manager.operation_scene_click = None
            manager.interaction_locked = False
        dialog.clear_preview()
        dialog.deleteLater()
    if not confirmed or not matches:
        return False
    manager.clear_scene_selection(render=False)
    manager.selected_face_ids.update(matches)
    manager._highlight_selected_faces(seed)
    manager.project_selection.changed()
    owner.report_status(summary)
    return True
