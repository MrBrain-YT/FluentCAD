"""Docked viewport review of the seed side of a native open-shell cut."""
from PySide6 import QtCore, QtWidgets

from UI.main.operation_fields import SelectionInput, clear_selection_button, preview_checkbox
from UI.main.panel_inputs import run_viewport_tool
from UI.main.shell_region_picker import ShellRegionPicker
from UI.model.shell_face_region import OpenShellTopology


_CHANGED = 'The visible shell or current document changed. Reopen Seed and Boundary.'
_FACE_BARRIERS = 'Choose visible faces on this shell to stop the region before them.'
_FREE_RIMS = 'Free shell rims stop the region automatically. Pick shared edges between the two sides.'


class ShellSeedBoundaryDialog(QtWidgets.QDialog):
    def __init__(self, owner, topology, translate):
        super().__init__(owner.window)
        self.owner, self.t = owner, translate
        self.manager = owner.action_manager
        self.plotter = self.manager.plotter
        self.graph = self.manager.parametric_graph
        self.document = getattr(getattr(owner, 'documents', None), 'current', None)
        self.topology = topology
        self.picker = ShellRegionPicker(self.manager, topology.source)
        self.source_id = topology.source.identity
        self.pick = 'seed'
        self.region = self.accepted_region = None
        self.actors = []
        self.edges = set()
        self.barriers = set()
        self.setWindowTitle(self.t('Seed and Boundary on Open Shell'))
        self.setObjectName('shellSeedBoundary')
        self.setProperty('cancelPickBeforeClose', True)
        layout = QtWidgets.QVBoxLayout(self)
        source = QtWidgets.QLabel(self.graph.feature_name(self.source_id), self)
        source.setTextFormat(QtCore.Qt.PlainText)
        source.setWordWrap(True)
        layout.addWidget(source)

        self.seed = QtWidgets.QComboBox(self)
        self.seed.setObjectName('shell-region-seed')
        self.seed.addItem(self.t('Select Seed Face'), None)
        for i, identity in enumerate(topology.face_sources):
            self.seed.addItem(self._face_caption(i, identity), i)
        controls = QtWidgets.QFormLayout()
        seed_row = QtWidgets.QWidget(self)
        seed_layout = QtWidgets.QHBoxLayout(seed_row)
        seed_layout.setContentsMargins(0, 0, 0, 0)
        seed_layout.addWidget(self.seed, 1)
        self.seed_pick = QtWidgets.QToolButton(seed_row)
        self.seed_pick.setText(self.t('Pick'))
        self.seed_pick.setAccessibleName(self.t('Pick seed face in canvas'))
        self.seed_pick.setCheckable(True)
        self.seed_pick.clicked.connect(lambda: self._toggle_pick('seed'))
        seed_layout.addWidget(self.seed_pick)
        seed_clear = clear_selection_button(self, self.t, 'Seed face', lambda: self.seed.setCurrentIndex(0))
        seed_layout.addWidget(seed_clear)
        controls.addRow(self.t('Seed face'), seed_row)
        self.boundary_kind = QtWidgets.QComboBox(self)
        self.boundary_kind.setObjectName('shell-region-boundary-kind')
        self.boundary_kind.addItem(self.t('Boundary edges'), 'edges')
        self.boundary_kind.addItem(self.t('Boundary faces'), 'faces')
        self.boundary_kind.currentIndexChanged.connect(self._boundary_kind_changed)
        controls.addRow(self.t('Boundary type'), self.boundary_kind)
        self.boundaries = SelectionInput(self.t('Boundary edges'), self._pick_boundary, self.clear_boundaries)
        self.boundaries.setObjectName('shell-region-boundaries')
        self.boundary_label = QtWidgets.QLabel(self.t('Boundary edges'), self)
        self.boundary_label.setBuddy(self.boundaries.button)
        controls.addRow(self.boundary_label, self.boundaries)
        layout.addLayout(controls)
        self.seed.currentIndexChanged.connect(self._seed_changed)

        self.edge_list = QtWidgets.QListWidget(self)
        self.edge_list.setObjectName('shell-region-seam-list')
        self.edge_list.setAccessibleName(self.t('Shared seam edges'))
        self.edge_list.setMaximumHeight(108)
        self.edge_rows = {}
        for edge in sorted(topology.seams):
            item = QtWidgets.QListWidgetItem(self.t('Shared edge {index}').format(index=edge + 1), self.edge_list)
            item.setData(QtCore.Qt.UserRole, edge)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Unchecked)
            self.edge_rows[edge] = item
        self.edge_list.itemChanged.connect(self._checked_edge)
        layout.addWidget(self.edge_list)
        self.face_list = QtWidgets.QListWidget(self)
        self.face_list.setObjectName('shell-region-face-list')
        self.face_list.setAccessibleName(self.t('Boundary faces'))
        self.face_list.setMaximumHeight(self.edge_list.maximumHeight())
        self.face_rows = {}
        for face, identity in enumerate(topology.face_sources):
            item = QtWidgets.QListWidgetItem(self._face_caption(face, identity), self.face_list)
            item.setData(QtCore.Qt.UserRole, face)
            item.setFlags(item.flags() | QtCore.Qt.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.Unchecked)
            self.face_rows[face] = item
        self.face_list.itemChanged.connect(self._checked_face)
        layout.addWidget(self.face_list)
        self.preview = preview_checkbox(self, self.t, self.refresh)
        layout.addWidget(self.preview)
        self.message = QtWidgets.QLabel(self)
        self.message.setWordWrap(True)
        self.message.setTextFormat(QtCore.Qt.PlainText)
        layout.addWidget(self.message)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.ok = self.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.ok.setText(self.t('Select Faces'))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.refresh()

    def _face_caption(self, face, identity):
        if identity in self.topology.loft_spans:
            return self.t('Loft span {index}').format(index=self.topology.loft_spans[identity])
        if identity in self.topology.extrusion_spans:
            return self.t('Extrusion span {index}').format(index=self.topology.extrusion_spans[identity])
        return self.t('Face {index}: {source}').format(index=face + 1, source=self.graph.feature_name(identity))

    def current(self):
        scene = getattr(self.owner, 'surface_body_scene', None)
        return (self.owner.action_manager is self.manager and self.manager.parametric_graph is self.graph
                and self.manager.plotter is self.plotter and scene is not None and scene.plotter is self.plotter
                and getattr(self.owner, 'timeline_preview', None) is None
                and getattr(getattr(self.owner, 'documents', None), 'current', None) is self.document
                and self.topology.current(scene.selection_source(self.graph, self.source_id)))

    def _toggle_pick(self, role):
        self.pick = None if self.pick == role else role
        self.refresh()

    def cancel_geometry_pick(self):
        if self.pick is None:
            return False
        self.pick = None
        self.refresh()
        return True

    def _seed_changed(self, *_):
        seed = self.seed.currentData()
        mode = self.boundary_kind.currentData()
        self.pick = mode if seed is not None and not self._draft(mode) else None
        self.refresh()

    def _draft(self, mode):
        return self.barriers if mode == 'faces' else self.edges

    def _boundary_kind_changed(self, *_):
        if self.pick in ('edges', 'faces'):
            self.pick = self.boundary_kind.currentData()
        self.refresh()

    def _pick_boundary(self, *_):
        self._toggle_pick(self.boundary_kind.currentData())

    def _checked_face(self, item):
        index = item.data(QtCore.Qt.UserRole)
        if item.checkState() == QtCore.Qt.Checked:
            if index == self.seed.currentData():
                with QtCore.QSignalBlocker(self.face_list):
                    item.setCheckState(QtCore.Qt.Unchecked)
                return
            self.barriers.add(index)
        else:
            self.barriers.discard(index)
        self.refresh()

    def clear_boundaries(self):
        if self.boundary_kind.currentData() == 'edges':
            self.clear_edges()
            return
        with QtCore.QSignalBlocker(self.face_list):
            for item in self.face_rows.values():
                item.setCheckState(QtCore.Qt.Unchecked)
        self.barriers.clear()
        if self.pick == 'faces':
            self.pick = None
        self.refresh()

    def _checked_edge(self, item):
        index = item.data(QtCore.Qt.UserRole)
        if item.checkState() == QtCore.Qt.Checked:
            self.edges.add(index)
        else:
            self.edges.discard(index)
        self.refresh()

    def clear_edges(self):
        with QtCore.QSignalBlocker(self.edge_list):
            for item in self.edge_rows.values():
                item.setCheckState(QtCore.Qt.Unchecked)
        self.edges.clear()
        if self.pick == 'edges':
            self.pick = None
        self.refresh()

    def clear_preview(self, *, render=True):
        for actor in self.actors:
            self.manager.highlight_renderer.RemoveActor(actor)
        self.actors.clear()
        if render:
            self.plotter.render()

    def _add_highlight(self, mesh, color, *, width=1., opacity=.56):
        if mesh is not None and mesh.n_cells:
            self.actors.append(self.manager._highlight_geometry(mesh, color, opacity=opacity, width=width))

    def refresh(self):
        self.clear_preview(render=False)
        self.region = None
        self.ok.setEnabled(False)
        if not self.current():
            self.message.setText(self.t(_CHANGED))
            self.plotter.render()
            return False
        seed = self.seed.currentData()
        self.seed_pick.setChecked(self.pick == 'seed')
        mode = self.boundary_kind.currentData()
        face_mode = mode == 'faces'
        self.edge_list.setVisible(not face_mode)
        self.face_list.setVisible(face_mode)
        field_name = self.t('Boundary faces' if face_mode else 'Boundary edges')
        self.boundary_label.setText(field_name)
        self.boundaries.button.setAccessibleName(self.t('Select Boundary Faces' if face_mode else 'Select Boundary Edges'))
        clear = self.t('Clear {field}').format(field=field_name)
        self.boundaries.clear_button.setAccessibleName(clear)
        self.boundaries.clear_button.setToolTip(clear)
        draft = self._draft(mode)
        count = '{count} boundary face(s) selected' if face_mode else '{count} boundary edge(s) selected'
        empty = 'Select Boundary Faces' if face_mode else 'Select Boundary Edges'
        label = self.t(count).format(count=len(draft)) if draft else self.t(empty)
        self.boundaries.set_selection(label, bool(draft), picking=self.pick == mode)
        if seed is not None:
            self._add_highlight(self.topology.mesh_for({seed}), '#f4a62a', opacity=.32)
        if face_mode:
            self._add_highlight(self.topology.mesh_for(draft), '#f2b638', opacity=.38)
        else:
            for index in sorted(self.edges):
                self._add_highlight(self.topology.seam_curve(index), '#f2b638', width=4., opacity=1.)
        if seed is None:
            self.message.setText(self.t('Pick a visible face of the open shell, or choose it by name.'))
        elif not draft:
            self.message.setText(self.t(_FACE_BARRIERS if face_mode else _FREE_RIMS))
        else:
            try:
                resolve = self.topology.region_from_faces if face_mode else self.topology.region
                self.region = resolve(seed, draft)
            except ValueError as exc:
                self.message.setText(self.t(str(exc)))
            else:
                self.ok.setEnabled(True)
                self.message.setText(self.t('Faces inside boundary: {count}').format(count=len(self.region.faces)))
                if self.preview.isChecked():
                    self._add_highlight(self.topology.mesh_for(self.region.faces), '#21b38e', opacity=.57)
        self.plotter.render()
        return self.region is not None

    def scene_click(self):
        if self.pick is None:
            return
        if not self.current():
            self.refresh()
            return
        face = self.picker.face_at_pointer()
        if face is None or not 0 <= face < len(self.topology.faces):
            return
        if self.pick == 'seed':
            choice = self.seed.findData(face)
            if choice == self.seed.currentIndex():
                self._seed_changed()
            else:
                self.seed.setCurrentIndex(choice)
        elif self.pick == 'faces':
            item = self.face_rows[face]
            item.setCheckState(QtCore.Qt.Unchecked if face in self.barriers else QtCore.Qt.Checked)
        else:
            candidates = self.topology.seam_edges(face)
            index = self.manager._nearest_edge(self.topology.edges, sorted(candidates), samples=65)
            if index is None:
                self.message.setText(self.t('Click closer to a shared edge of the shell.'))
                return
            item = self.edge_rows[index]
            item.setCheckState(QtCore.Qt.Unchecked if index in self.edges else QtCore.Qt.Checked)

    def accept(self):
        if self.refresh():
            self.accepted_region = self.region
            super().accept()


def select_shell_region(owner, identity):
    manager = owner.action_manager
    scene = getattr(owner, 'surface_body_scene', None)
    if (scene is None or not owner._direct_model_allowed() or not manager.scene_selection_enabled()
            or manager.operation_scene_click is not None):
        return False
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    source = scene.selection_source(manager.parametric_graph, identity)
    if source is None:
        owner.report_status(tr('Show the selected open shell before picking its region.'))
        return False
    try:
        topology = OpenShellTopology(source)
        dialog = ShellSeedBoundaryDialog(owner, topology, tr)
    except ValueError as exc:
        owner.report_status(tr(str(exc)))
        return False
    callback = dialog.scene_click
    manager.operation_scene_click = callback
    manager.interaction_locked = True
    manager.clear_scene_hover()
    try:
        confirmed = run_viewport_tool(owner, dialog) == QtWidgets.QDialog.Accepted
        if not confirmed:
            return False
        if not dialog.current():
            owner.report_status(tr(_CHANGED))
            return False
        selected = dialog.accepted_region
    finally:
        if manager.operation_scene_click is callback:
            manager.operation_scene_click = None
            manager.interaction_locked = False
        dialog.clear_preview()
        dialog.deleteLater()
    if selected is None or not manager.project_selection.select_shell_region(selected, topology):
        return False
    owner.model_browser.sync_scene_selection()
    if topology.can_copy_form_charts:
        summary = 'Selected {count} original Form chart(s). Copy Original Form Charts uses this selection.'
    elif topology.can_unstitch:
        summary = 'Selected {count} shell face(s). Unstitch Faces as Copies uses this selection.'
    elif topology.extrusion_spans:
        summary = 'Selected {count} extruded shell face(s).'
    else:
        summary = 'Selected {count} ruled loft face(s).'
    owner.report_status(tr(summary).format(count=len(selected.faces)))
    return True
