"""Select individual solids and mesh tessellation settings before export."""



from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.export_overwrite_review import review_export_targets
from UI.main.panel_inputs import viewport_notice
from UI.main.export_dialog import ExportPage, export_file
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


def _add_preview_meshes(viewer, geometries):
    import numpy as np
    import pyvista as pv

    for geometry in geometries:
        # Fixed-size cells preserve the original Indexed mesh, never render a
        # second tessellation or merge vertices that differ in export output.
        cells = np.empty((len(geometry.facets), 4), dtype=np.int64)
        cells[:, 0], cells[:, 1:] = 3, geometry.facets
        mesh = pv.PolyData(geometry.points, cells.ravel())
        viewer.add_mesh(mesh, color='#8bbcf4', show_edges=True, edge_color='#34516d',
                        line_width=1, smooth_shading=False, reset_camera=False, render=False)


class MeshPreviewImage(QtWidgets.QLabel):
    """Scale a detached preview to the dock width without resizing the dock."""

    def __init__(self):
        super().__init__(alignment=QtCore.Qt.AlignCenter)
        self._source = QtGui.QPixmap()
        self.setMinimumSize(1, 150)
        self.setMaximumHeight(240)
        self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)

    def sizeHint(self):
        return QtCore.QSize(1, 220)

    def show_image(self, image):
        self._source = QtGui.QPixmap.fromImage(image)
        self._scale()

    def clear(self):
        self._source = QtGui.QPixmap()
        super().clear()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._scale()

    def _scale(self):
        if self._source.isNull():
            return
        available = self.contentsRect().size()
        if available.width() <= 0 or available.height() <= 0:
            return
        ratio = self.devicePixelRatioF()
        pixels = QtCore.QSize(max(1, int(available.width() * ratio)),
                              max(1, int(available.height() * ratio)))
        pixmap = self._source.scaled(pixels, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        pixmap.setDevicePixelRatio(ratio)
        self.setPixmap(pixmap)


class MeshExportDialog(QtWidgets.QDialog):
    def __init__(self, names, selection=(), parent=None, *, part=None, allowed_indices=None, source_name=None,
                 translate=str):
        super().__init__(parent)
        self.translate = tr = translate
        self.setWindowTitle('Save As Mesh')
        self.resize(430, 410)
        self.part = part
        self.prepared = None
        self._preview_viewer = None
        self._displayed_body = None
        self._preview_generation = 0
        self._preview_busy = False
        self._closed = False
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel(tr('Bodies to export (world coordinates, millimeters)')))
        if source_name:
            scope = QtWidgets.QLabel(source_name)
            scope.setTextFormat(QtCore.Qt.PlainText)
            scope.setProperty('shellLiteralText', True)
            layout.addWidget(scope)
        self.bodies = QtWidgets.QListWidget()
        self.bodies.setAccessibleName(tr('Bodies to export'))
        offered = tuple(range(len(names))) if allowed_indices is None else tuple(allowed_indices)
        chosen = set(selection) or set(offered)
        for index in offered:
            item = QtWidgets.QListWidgetItem(names[index], self.bodies)
            item.setData(QtCore.Qt.UserRole, index)
            item.setCheckState(QtCore.Qt.Checked if index in chosen else QtCore.Qt.Unchecked)
        layout.addWidget(self.bodies)
        checks = QtWidgets.QHBoxLayout()
        for text, state in [('Select all', QtCore.Qt.Checked), ('Clear', QtCore.Qt.Unchecked)]:
            button = QtWidgets.QPushButton(tr(text))
            button.clicked.connect(lambda _checked=False, state=state: self._check_all(state))
            checks.addWidget(button)
        checks.addStretch()
        layout.addLayout(checks)
        form = QtWidgets.QFormLayout()
        self.format = QtWidgets.QComboBox()
        self.format.addItem(tr('STL Binary'), 'stl-binary')
        self.format.addItem(tr('STL ASCII'), 'stl-ascii')
        self.format.addItem('3MF', '3mf')
        form.addRow(tr('Encoding'), self.format)
        self.encoding_label = form.labelForField(self.format)
        self.structure = QtWidgets.QComboBox()
        self.structure.addItem(tr('One file'), False)
        self.structure.addItem(tr('One file per body'), True)
        form.addRow(tr('Structure'), self.structure)
        self.refinement = QtWidgets.QComboBox()
        for name in ('Standard', 'High', 'Custom'):
            self.refinement.addItem(tr(name), name.casefold())
        form.addRow(tr('Refinement'), self.refinement)
        self.deviation = QtWidgets.QDoubleSpinBox()
        self.deviation.setDecimals(4)
        self.deviation.setRange(0.0001, 1000)
        self.deviation.setSingleStep(.01)
        self.deviation.setSuffix(tr(' mm'))
        form.addRow(tr('Surface deviation'), self.deviation)
        self.angle = QtWidgets.QDoubleSpinBox()
        self.angle.setDecimals(1)
        self.angle.setRange(0.1, 90)
        self.angle.setSuffix('°')
        form.addRow(tr('Normal deviation'), self.angle)
        self.edge_enabled, self.max_edge = self._quality_row(
            form, 'Maximum edge length', MIN_EDGE_LENGTH_MM, MAX_EDGE_LENGTH_MM, 5., ' mm', 4,
            'Subdivide the existing triangles without changing the approximated surfaces.')
        self.aspect_enabled, self.max_aspect = self._quality_row(
            form, 'Maximum aspect ratio', 1.155, MAX_ASPECT_RATIO, 10., '', 3,
            'Limit the longest edge divided by the shortest altitude. '
            'May refine supported surfaces without changing the source model.')
        layout.addLayout(form)

        self.preview_button = QtWidgets.QPushButton(tr('Preview triangulation'))
        self.preview_button.clicked.connect(self._request_preview)
        self.preview_status = QtWidgets.QLabel(tr('Preview is optional. No files are written.'))
        self.preview_status.setWordWrap(True)
        self.preview_panel = QtWidgets.QWidget()
        self.preview_layout = QtWidgets.QVBoxLayout(self.preview_panel)
        self.preview_layout.setContentsMargins(0, 0, 0, 0)
        self.preview_body = QtWidgets.QComboBox()
        self.preview_body.setObjectName('meshPreviewBody')
        self.preview_body.setAccessibleName(tr('Bodies shown in preview'))
        self.preview_body.setToolTip(tr('Change only the preview. The checked bodies above will still be exported.'))
        self.preview_layout.addWidget(self.preview_body)
        self.preview_body_stats = QtWidgets.QLabel()
        self.preview_body_stats.setWordWrap(True)
        self.preview_layout.addWidget(self.preview_body_stats)
        self.preview_body.currentIndexChanged.connect(self._render_preview_view)
        self.preview_orientation = QtWidgets.QComboBox()
        self.preview_orientation.setAccessibleName(tr('Preview orientation'))
        for title, orientation in (('Isometric', 'iso'), ('Front', 'xz'), ('Top', 'xy'), ('Right', 'yz')):
            self.preview_orientation.addItem(tr(title), orientation)
        self.preview_layout.addWidget(self.preview_orientation)
        self.preview_image = MeshPreviewImage()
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

    def _quality_row(self, form, title, lower, upper, initial, suffix, decimals, tooltip):
        title, tooltip = self.translate(title), self.translate(tooltip)
        enabled = QtWidgets.QCheckBox(title)
        enabled.setToolTip(tooltip)
        value = QtWidgets.QDoubleSpinBox()
        value.setAccessibleName(title)
        value.setDecimals(decimals)
        value.setRange(lower, upper)
        value.setValue(initial)
        value.setSuffix(self.translate(suffix))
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
        return tuple(self.bodies.item(row).data(QtCore.Qt.UserRole) for row in range(self.bodies.count())
                     if self.bodies.item(row).checkState() == QtCore.Qt.Checked)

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
        self.preview_status.setText(self.translate('Settings changed. Preview again to see the current triangulation.'
                                    if self._preview_busy else
                                    'Preview first to validate mesh quality limits. No files are written.'
                                    if self._needs_quality_validation() else 'Preview is optional. No files are written.'))
        self._sync_buttons()

    def _hide_preview(self):
        self.preview_panel.hide()
        self.preview_image.clear()
        self.preview_body_stats.clear()
        with QtCore.QSignalBlocker(self.preview_body):
            self.preview_body.clear()
        self._displayed_body = None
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
            self.preview_status.setText(self.translate('A previous preview is finishing. Try again in a moment.'))
            return
        self._preview_busy = True
        self.preview_status.setText(self.translate('Preparing exact export triangles…'))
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
            self.preview_status.setText(self.translate(error))
            return
        self.prepared = result
        self._sync_buttons()
        count = len(result.key[0])
        label = 'body' if count == 1 else 'bodies'
        faces = 'face' if result.source_face_count == 1 else 'faces'
        self.preview_status.setText(self.translate(
            '{count} {label} · {faces:,} CAD {unit} · {triangles:,} triangles').format(
                count=count, label=label, faces=result.source_face_count, unit=faces,
                triangles=result.triangle_count))
        labels = {self.bodies.item(row).data(QtCore.Qt.UserRole): self.bodies.item(row).text()
                  for row in range(self.bodies.count())}
        with QtCore.QSignalBlocker(self.preview_body):
            self.preview_body.clear()
            self.preview_body.addItem(self.translate('Preview all checked bodies'), None)
            for body in result.preview_bodies:
                index = body.body_index
                self.preview_body.addItem(f'{index + 1}. {labels[index]}', index)
        self.preview_body.setVisible(len(result.preview_bodies) > 1)
        try:
            if self._preview_viewer is None:
                import pyvista as pv
                # Keep this renderer completely separate from the live model
                # and avoid requiring a second Qt/native graphics surface.
                self._preview_viewer = pv.Plotter(off_screen=True, window_size=(720, 440))
                self._preview_viewer.set_background('#172230')
            self._render_preview_view()
        except (ValueError, RuntimeError, TypeError, ImportError) as exc:
            self._hide_preview()
            message = self.translate('View unavailable: {error}').format(error=exc)
            self.preview_status.setText(f'{self.preview_status.text()}. {message}')

    @QtCore.Slot()
    def _render_preview_view(self):
        if self._closed or self.prepared is None or self._preview_viewer is None:
            return
        viewer = self._preview_viewer
        try:
            import numpy as np

            index = self.preview_body.currentData()
            scope = (self._preview_generation, index)
            if self._displayed_body != scope:
                if index is None:
                    geometries = self.prepared.preview
                    self.preview_body_stats.clear()
                else:
                    body = next(body for body in self.prepared.preview_bodies if body.body_index == index)
                    geometries = (body.isolate(self.prepared.preview),)
                    faces = 'face' if body.source_face_count == 1 else 'faces'
                    self.preview_body_stats.setText(self.translate(
                        '{faces:,} CAD {unit} · {triangles:,} triangles in view').format(
                            faces=body.source_face_count, unit=faces, triangles=body.facet_count))
                viewer.clear()
                _add_preview_meshes(viewer, geometries)
                self._displayed_body = scope
            viewer.camera_position = self.preview_orientation.currentData()
            viewer.reset_camera(render=False)
            viewer.render()
            rgb = np.ascontiguousarray(viewer.screenshot(return_img=True, transparent_background=False)[:, :, :3])
            height, width = rgb.shape[:2]
            image = QtGui.QImage(rgb.data, width, height, rgb.strides[0], QtGui.QImage.Format_RGB888)
            self.preview_image.show_image(image)
            self.preview_panel.show()
        except (ValueError, RuntimeError, TypeError, ImportError) as exc:
            self.preview_image.clear()
            self.preview_body_stats.clear()
            viewer.clear()
            self._displayed_body = None
            self.preview_status.setText(self.translate('Could not draw the triangulation: {error}').format(error=exc))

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


def component_mesh_scope(graph, occurrence):
    """Return body indices/identities from the picked occurrence only."""
    from UI.model.component_graph import root_component_solids

    record, members = root_component_solids(graph, occurrence)
    return record.definition.name, members


def save_mesh_command(owner, *, component=None):
    return export_file(owner, 'stl', component=component)


def solid_mesh_page(owner, key, *, component=None):
    manager = owner.action_manager
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    part = manager.current_part
    graph = getattr(manager, 'parametric_graph', None)
    document = getattr(getattr(owner, 'documents', None), 'current', None)

    def status(message):
        notify = getattr(owner, 'report_status', None)
        if notify is not None:
            notify(tr(message))
        else:
            owner.window.statusBar().showMessage(tr(message), 5000)

    if part is None or not (bodies := tuple(part.solids())):
        raise ValueError('Create a solid body first.')
    if manager.interaction_locked or manager.sketch_editing:
        raise ValueError('Finish the active operation first.')
    keys = tuple(getattr(manager, 'project_selection', {}).keys())
    picked = {identity for kind, identity in keys if kind == 'component'}
    if component is None:
        if len(picked) > 1:
            raise ValueError('Select one component at a time to export as mesh.')
        if picked:
            component, = picked
    title, scope, allowed = None, None, None
    if component is not None:
        if graph is None or graph.latest_solid is not part:
            raise ValueError('The component display no longer matches the source model.')
        title, scope = component_mesh_scope(graph, component)
        allowed = tuple(index for index, _ in scope)

    def verify_source():
        if (owner.action_manager is not manager or manager.current_part is not part
                or manager.interaction_locked or manager.sketch_editing
                or getattr(manager, 'parametric_graph', None) is not graph
                or getattr(getattr(owner, 'documents', None), 'current', None) is not document):
            raise ValueError('The source model changed. Reopen Save As Mesh to export it.')
        if component is not None and component_mesh_scope(graph, component)[1] != scope:
            raise ValueError('The component bodies changed. Reopen Save As Mesh to export them.')

    if allowed is not None:
        indices = set(allowed)
    else:
        indices = {index for kind, index in keys if kind == 'body'}
        faces = set(getattr(manager, 'selected_face_ids', ())) | {getattr(manager, 'selected_face_id', None)}
        topology = manager._cached_solid_topology() if any(type(f) is int and f >= 0 for f in faces) else None
        if topology is not None:
            mapping = topology[1]
            indices.update(int(mapping[face]) for face in faces if type(face) is int and 0 <= face < len(mapping))
        indices.intersection_update(range(len(bodies)))
    names = [tr('Body {number}').format(number=index + 1) for index in range(len(bodies))]
    browser = getattr(owner, 'model_browser', None)
    if browser is not None:
        for index in range(len(bodies)):
            if (item := browser.object_rows.get(('body', index))) is not None:
                names[index] = item.text(0)
    dialog = MeshExportDialog(names, indices, owner.window, part=part, allowed_indices=allowed, source_name=title, translate=tr)
    dialog.bodies.setMaximumHeight(max(70, min(140, dialog.bodies.count() * 26 + 6)))
    if key == 'stl':
        dialog.format.removeItem(dialog.format.findData('3mf'))
    else:
        dialog.format.setCurrentIndex(dialog.format.findData('3mf'))
        dialog.format.hide()
        dialog.encoding_label.hide()

    def publish(path):
        selected, options, prepared = dialog.selected_indices(), dialog.options(), dialog.prepared
        if not selected or allowed is not None and not set(selected).issubset(allowed):
            return False
        if dialog._needs_quality_validation() and prepared is None:
            return False
        verify_source()
        is_3mf = options['format_name'] == '3mf'
        outputs = mesh_output_paths(path, selected, separate=options['separate'], format_name=options['format_name'])
        unchanged = review_export_targets(owner, outputs, identity='meshExportOverwriteReview',
                                          title='Replace mesh files?', prompt='Replace these existing mesh files?',
                                          translate=tr)
        if unchanged is None:
            return False

        def before_replace():
            verify_source()
            unchanged()

        colors = None
        if is_3mf and browser is not None:
            from UI.model.body_appearance import resolve_body_appearances

            colors = resolve_body_appearances(browser.body_appearance_snapshot(), bodies, browser._current_body_ids())
        before_replace()
        save_mesh(part, path, selected, names=names, colors=colors, prepared=prepared,
                  before_replace=before_replace, **options)
        status(tr('Exported {count} mesh file(s).').format(count=len(outputs)))
        return True

    def save(path):
        try:
            return publish(path)
        except (ValueError, OSError, RuntimeError) as exc:
            viewport_notice(owner, 'Save As Mesh', str(exc), warning=True)
            return False

    return ExportPage(dialog, save, dialog.buttons.button(QtWidgets.QDialogButtonBox.Save), title or '')
