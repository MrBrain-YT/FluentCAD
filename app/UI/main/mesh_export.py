"""Select individual solids and mesh tessellation settings before export."""


from PySide6 import QtCore, QtGui, QtWidgets

from UI.model.mesh_export import MESH_REFINEMENT, mesh_output_paths, prepare_mesh, save_mesh
from UI.model.mesh_export_quality import MAX_ASPECT_RATIO, MAX_EDGE_LENGTH_MM, MIN_EDGE_LENGTH_MM


class _PreviewSignals(QtCore.QObject):
    finished = QtCore.Signal(int, object, str)


class _PreviewJob(QtCore.QRunnable):
    def __init__(self, generation, part, indices, options):
        super().__init__()
        self.signals = _PreviewSignals()
        self.generation, self.part, self.indices, self.options = generation, part, indices, options

    def run(self):
        try:
            result = prepare_mesh(self.part, self.indices, include_preview=True, **self.options)
        except Exception as exc:
            self.signals.finished.emit(self.generation, None, str(exc) or 'Could not prepare the mesh preview.')
        else:
            self.signals.finished.emit(self.generation, result, '')


_preview_pool = None


def _mesh_preview_pool():
    global _preview_pool
    if _preview_pool is None:
        # OCC may finish its current native mesh after Cancel. Only one preview
        # per application is allowed to run; no canceled requests pile up.
        _preview_pool = QtCore.QThreadPool()
        _preview_pool.setMaxThreadCount(1)
    return _preview_pool


def _add_preview_meshes(viewer, result):
    import numpy as np
    import pyvista as pv

    for geometry in result.preview:
        # Fixed-size cells preserve the original Indexed mesh, never render a
        # second tessellation or merge vertices that differ in export output.
        cells = np.empty((len(geometry.facets), 4), dtype=np.int64)
        cells[:, 0], cells[:, 1:] = 3, geometry.facets
        mesh = pv.PolyData(geometry.points, cells.ravel())
        viewer.add_mesh(mesh, color='#8bbcf4', show_edges=True, edge_color='#34516d',
                        line_width=1, smooth_shading=False, reset_camera=False, render=False)


class MeshExportDialog(QtWidgets.QDialog):
    def __init__(self, names, selection=(), parent=None, *, part=None):
        super().__init__(parent)
        self.setWindowTitle('Save As Mesh')
        self.resize(430, 410)
        self.part = part
        self.prepared = None
        self._preview_viewer = None
        self._preview_generation = 0
        self._preview_busy = False
        self._closed = False
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel('Bodies to export (world coordinates, millimeters)'))
        self.bodies = QtWidgets.QListWidget()
        self.bodies.setAccessibleName('Bodies to export')
        chosen = set(selection) or set(range(len(names)))
        for index, name in enumerate(names):
            item = QtWidgets.QListWidgetItem(name, self.bodies)
            item.setCheckState(QtCore.Qt.Checked if index in chosen else QtCore.Qt.Unchecked)
        layout.addWidget(self.bodies)
        checks = QtWidgets.QHBoxLayout()
        for text, state in [('Select all', QtCore.Qt.Checked), ('Clear', QtCore.Qt.Unchecked)]:
            button = QtWidgets.QPushButton(text)
            button.clicked.connect(lambda _checked=False, state=state: self._check_all(state))
            checks.addWidget(button)
        checks.addStretch()
        layout.addLayout(checks)
        form = QtWidgets.QFormLayout()
        self.format = QtWidgets.QComboBox()
        self.format.addItem('STL Binary', 'stl-binary')
        self.format.addItem('STL ASCII', 'stl-ascii')
        self.format.addItem('3MF', '3mf')
        form.addRow('Format', self.format)
        self.structure = QtWidgets.QComboBox()
        self.structure.addItem('One file', False)
        self.structure.addItem('One file per body', True)
        form.addRow('Structure', self.structure)
        self.refinement = QtWidgets.QComboBox()
        for name in ('Standard', 'High', 'Custom'):
            self.refinement.addItem(name, name.casefold())
        form.addRow('Refinement', self.refinement)
        self.deviation = QtWidgets.QDoubleSpinBox()
        self.deviation.setDecimals(4)
        self.deviation.setRange(0.0001, 1000)
        self.deviation.setSingleStep(.01)
        self.deviation.setSuffix(' mm')
        form.addRow('Surface deviation', self.deviation)
        self.angle = QtWidgets.QDoubleSpinBox()
        self.angle.setDecimals(1)
        self.angle.setRange(0.1, 90)
        self.angle.setSuffix('°')
        form.addRow('Normal deviation', self.angle)
        self.edge_enabled, self.max_edge = self._quality_row(
            form, 'Maximum edge length', MIN_EDGE_LENGTH_MM, MAX_EDGE_LENGTH_MM, 5., ' mm', 4,
            'Subdivide the existing triangles without changing the approximated surfaces.')
        self.aspect_enabled, self.max_aspect = self._quality_row(
            form, 'Maximum aspect ratio', 1.155, MAX_ASPECT_RATIO, 10., '', 3,
            'Reject over-stretched triangles (longest edge divided by shortest altitude). '
            'Does not reshape or optimize the mesh.')
        layout.addLayout(form)

        self.preview_button = QtWidgets.QPushButton('Preview triangulation')
        self.preview_button.clicked.connect(self._request_preview)
        self.preview_status = QtWidgets.QLabel('Preview is optional. No files are written.')
        self.preview_status.setWordWrap(True)
        self.preview_panel = QtWidgets.QWidget()
        self.preview_layout = QtWidgets.QVBoxLayout(self.preview_panel)
        self.preview_layout.setContentsMargins(0, 0, 0, 0)
        self.preview_orientation = QtWidgets.QComboBox()
        for title, orientation in (('Isometric', 'iso'), ('Front', 'xz'), ('Top', 'xy'), ('Right', 'yz')):
            self.preview_orientation.addItem(title, orientation)
        self.preview_layout.addWidget(self.preview_orientation)
        self.preview_image = QtWidgets.QLabel(alignment=QtCore.Qt.AlignCenter)
        self.preview_image.setMinimumHeight(220)
        self.preview_layout.addWidget(self.preview_image)
        self.preview_orientation.currentIndexChanged.connect(self._render_preview_view)
        self.preview_panel.hide()
        if part is not None:
            layout.addWidget(self.preview_button)
            layout.addWidget(self.preview_status)
            layout.addWidget(self.preview_panel, 1)

        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.bodies.itemChanged.connect(self._selection_changed)
        self.refinement.currentIndexChanged.connect(self._refinement_changed)
        for box in (self.format, self.structure):
            box.currentIndexChanged.connect(self._invalidate_preview)
        for spin in (self.deviation, self.angle, self.max_edge, self.max_aspect):
            spin.setKeyboardTracking(False)
            spin.valueChanged.connect(self._invalidate_preview)
        for enabled in (self.edge_enabled, self.aspect_enabled):
            enabled.toggled.connect(self._quality_changed)
        self._selection_changed()
        self._refinement_changed()

    @staticmethod
    def _quality_row(form, title, lower, upper, initial, suffix, decimals, tooltip):
        enabled = QtWidgets.QCheckBox(title)
        enabled.setToolTip(tooltip)
        value = QtWidgets.QDoubleSpinBox()
        value.setAccessibleName(title)
        value.setDecimals(decimals)
        value.setRange(lower, upper)
        value.setValue(initial)
        value.setSuffix(suffix)
        value.setToolTip(tooltip)
        row = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(enabled)
        layout.addWidget(value, 1)
        form.addRow(row)
        return enabled, value

    def _quality_options(self):
        custom = self.refinement.currentData() == 'custom'
        return dict(max_edge_length=self.max_edge.value() if custom and self.edge_enabled.isChecked() else None,
                    max_aspect_ratio=self.max_aspect.value() if custom and self.aspect_enabled.isChecked() else None)

    def _quality_changed(self, *_):
        custom = self.refinement.currentData() == 'custom'
        for check, value in ((self.edge_enabled, self.max_edge), (self.aspect_enabled, self.max_aspect)):
            check.setEnabled(custom)
            value.setEnabled(custom and check.isChecked())
        self._invalidate_preview()

    def selected_indices(self):
        return tuple(index for index in range(self.bodies.count())
                     if self.bodies.item(index).checkState() == QtCore.Qt.Checked)

    def options(self):
        return dict(format_name=self.format.currentData(), separate=self.structure.currentData(),
                    deviation=self.deviation.value(), normal_angle=self.angle.value(), **self._quality_options())

    def _sync_buttons(self):
        selected = bool(self.selected_indices())
        validated = self.prepared is not None or not self._needs_quality_validation()
        self.buttons.button(QtWidgets.QDialogButtonBox.Save).setEnabled(selected and not self._preview_busy and validated)
        self.preview_button.setEnabled(selected and self.part is not None and not self._preview_busy)

    def _needs_quality_validation(self):
        return self.part is not None and any(value is not None for value in self._quality_options().values())

    def _selection_changed(self):
        self._invalidate_preview()

    def _invalidate_preview(self, *_value):
        self._preview_generation += 1
        self.prepared = None
        self._hide_preview()
        self.preview_status.setText('Settings changed. Preview again to see the current triangulation.'
                                    if self._preview_busy else
                                    'Preview first to validate mesh quality limits. No files are written.'
                                    if self._needs_quality_validation() else 'Preview is optional. No files are written.')
        self._sync_buttons()

    def _hide_preview(self):
        self.preview_panel.hide()
        self.preview_image.clear()
        if self._preview_viewer is not None:
            self._preview_viewer.clear()

    @QtCore.Slot()
    def _request_preview(self):
        if self._closed or self._preview_busy or self.part is None or not self.selected_indices():
            return
        if self.prepared is not None:
            self._render_preview_view()
            return
        job = _PreviewJob(self._preview_generation, self.part, self.selected_indices(), self.options())
        job.signals.finished.connect(self._show_preview, QtCore.Qt.QueuedConnection)
        if not _mesh_preview_pool().tryStart(job):
            self.preview_status.setText('A previous preview is finishing. Try again in a moment.')
            return
        self._preview_busy = True
        self.preview_status.setText('Preparing exact export triangles…')
        self._sync_buttons()

    @QtCore.Slot(int, object, str)
    def _show_preview(self, generation, result, error):
        if self._closed:
            return
        self._preview_busy = False
        self._sync_buttons()
        if generation != self._preview_generation:
            return
        if result is None:
            self.preview_status.setText(error)
            return
        self.prepared = result
        self._sync_buttons()
        count = len(result.key[0])
        label = 'body' if count == 1 else 'bodies'
        faces = 'face' if result.source_face_count == 1 else 'faces'
        self.preview_status.setText(f'{count} {label} · {result.source_face_count:,} CAD {faces} · '
                                    f'{result.triangle_count:,} triangles')
        try:
            if self._preview_viewer is None:
                import pyvista as pv
                # Keep this renderer completely separate from the live model
                # and avoid requiring a second Qt/native graphics surface.
                self._preview_viewer = pv.Plotter(off_screen=True, window_size=(720, 440))
                self._preview_viewer.set_background('#172230')
            _add_preview_meshes(self._preview_viewer, result)
            self._render_preview_view()
        except (ValueError, RuntimeError, TypeError, ImportError) as exc:
            self._hide_preview()
            self.preview_status.setText(f'{self.preview_status.text()}. View unavailable: {exc}')

    @QtCore.Slot()
    def _render_preview_view(self):
        if self._closed or self.prepared is None or self._preview_viewer is None:
            return
        try:
            import numpy as np

            viewer = self._preview_viewer
            viewer.camera_position = self.preview_orientation.currentData()
            viewer.reset_camera(render=False)
            viewer.render()
            rgb = np.ascontiguousarray(viewer.screenshot(return_img=True, transparent_background=False)[:, :, :3])
            height, width = rgb.shape[:2]
            image = QtGui.QImage(rgb.data, width, height, rgb.strides[0], QtGui.QImage.Format_RGB888)
            thumbnail = QtGui.QPixmap.fromImage(image).scaled(
                360, 220, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
            self.preview_image.setPixmap(thumbnail)
            self.preview_panel.show()
        except (ValueError, RuntimeError, TypeError) as exc:
            self._hide_preview()
            self.preview_status.setText(f'Could not draw the triangulation: {exc}')

    def done(self, result):
        self._closed = True
        if result != QtWidgets.QDialog.Accepted:
            self.prepared = None
        if self._preview_viewer is not None:
            self._preview_viewer.close()
            self._preview_viewer = None
        super().done(result)

    def _check_all(self, state):
        with QtCore.QSignalBlocker(self.bodies):
            for index in range(self.bodies.count()):
                self.bodies.item(index).setCheckState(state)
        self._selection_changed()

    def _refinement_changed(self):
        preset = MESH_REFINEMENT.get(self.refinement.currentData())
        if preset:
            self.deviation.setValue(preset[0])
            self.angle.setValue(preset[1])
        self.deviation.setEnabled(not preset)
        self.angle.setEnabled(not preset)
        self._quality_changed()


def save_mesh_command(owner):
    manager = owner.action_manager
    part = manager.current_part
    if part is None or not (bodies := tuple(part.solids())):
        QtWidgets.QMessageBox.information(owner.window, 'Save As Mesh', 'Create a solid body first.')
        return
    if manager.interaction_locked or manager.sketch_editing:
        QtWidgets.QMessageBox.information(owner.window, 'Save As Mesh', 'Finish the active operation first.')
        return
    keys = manager.project_selection.keys()
    indices = {index for kind, index in keys if kind == 'body'}
    faces = set(manager.selected_face_ids) | {manager.selected_face_id}
    topology = manager._cached_solid_topology()
    if topology is not None:
        mapping = topology[1]
        indices.update(int(mapping[face]) for face in faces if type(face) is int and 0 <= face < len(mapping))
    indices.intersection_update(range(len(bodies)))
    names = [f'Body {index + 1}' for index in range(len(bodies))]
    browser = getattr(owner, 'model_browser', None)
    if browser is not None:
        for index in range(len(bodies)):
            if (item := browser.object_rows.get(('body', index))) is not None:
                names[index] = item.text(0)
    dialog = MeshExportDialog(names, indices, owner.window, part=part)
    if dialog.exec() != QtWidgets.QDialog.Accepted:
        return
    selected, options, prepared = dialog.selected_indices(), dialog.options(), dialog.prepared
    if dialog._needs_quality_validation() and prepared is None:
        return
    if manager.current_part is not part:
        return
    file_dialog_options = (QtWidgets.QFileDialog.DontConfirmOverwrite if options['separate']
                           else QtWidgets.QFileDialog.Option(0))
    is_3mf = options['format_name'] == '3mf'
    filter_name = '3MF model (*.3mf)' if is_3mf else 'STL mesh (*.stl)'
    path, _ = QtWidgets.QFileDialog.getSaveFileName(owner.window, 'Save As Mesh', '', filter_name,
                                                    options=file_dialog_options)
    if not path:
        return
    outputs = mesh_output_paths(path, selected, separate=options['separate'], format_name=options['format_name'])
    # Prompts refer to actual files, not a base name that will never be written.
    collisions = [output.name for output in outputs if output.exists() and
                  (options['separate'] or str(output) != path)]
    if collisions:
        listed = ', '.join(collisions[:8]) + (', …' if len(collisions) > 8 else '')
        if QtWidgets.QMessageBox.question(owner.window, 'Replace mesh files?',
                                          f'Replace {len(collisions)} existing file(s)?\n{listed}',
                                          QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                                          QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
            return
    try:
        colors = None
        if is_3mf and browser is not None:
            from UI.model.body_appearance import resolve_body_appearances
            colors = resolve_body_appearances(browser.body_appearance_snapshot(), bodies, browser._current_body_ids())
        if manager.current_part is not part:
            return
        save_mesh(part, path, selected, names=names, colors=colors, prepared=prepared, **options)
        owner.window.statusBar().showMessage(f'Exported {len(outputs)} mesh file(s).', 5000)
    except (ValueError, OSError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, 'Save As Mesh', str(exc))
