"""Docked viewport review of the seed side of a native open-shell cut."""
from PySide6 import QtCore, QtWidgets

from UI.main.operation_fields import SelectionInput, clear_selection_button, preview_checkbox
from UI.main.panel_inputs import run_viewport_tool
from UI.main.shell_region_picker import ShellRegionPicker
from UI.model.shell_face_region import OpenShellTopology


_CHANGED = 'The visible shell or current document changed. Reopen Seed and Boundary.'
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
            self.seed.addItem(self.t('Face {index}: {source}').format(
                index=i + 1, source=self.graph.feature_name(identity)), i)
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
        self.boundaries = SelectionInput(self.t('Boundary edges'), lambda *_: self._toggle_pick('edges'), self.clear_edges)
        self.boundaries.setObjectName('shell-region-boundaries')
        controls.addRow(self.t('Boundary edges'), self.boundaries)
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
        self.pick = 'edges' if seed is not None and not self.edges else None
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
        label = self.t('{count} boundary edge(s) selected').format(count=len(self.edges)) if self.edges else self.t('Select Boundary Edges')
        self.boundaries.set_selection(label, bool(self.edges), picking=self.pick == 'edges')
        if seed is not None:
            self._add_highlight(self.topology.mesh_for({seed}), '#f4a62a', opacity=.32)
        for index in sorted(self.edges):
            self._add_highlight(self.topology.seam_curve(index), '#f2b638', width=4., opacity=1.)
        if seed is None:
            self.message.setText(self.t('Pick a visible face of the open shell, or choose it by name.'))
        elif not self.edges:
            self.message.setText(self.t(_FREE_RIMS))
        else:
            try:
                self.region = self.topology.region(seed, self.edges)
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
    owner.report_status(tr('Selected {count} shell face(s). Unstitch Faces as Copies uses this selection.').format(
        count=len(selected.faces)))
    return True
