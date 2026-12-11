"""Select individual solids and mesh tessellation settings before export."""


from PySide6 import QtCore, QtWidgets

from UI.model.mesh_export import MESH_REFINEMENT, mesh_output_paths, save_mesh


class MeshExportDialog(QtWidgets.QDialog):
    def __init__(self, names, selection=(), parent=None):
        super().__init__(parent)
        self.setWindowTitle('Save As Mesh')
        self.resize(430, 410)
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
        layout.addLayout(form)

        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Save | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.bodies.itemChanged.connect(self._selection_changed)
        self.refinement.currentIndexChanged.connect(self._refinement_changed)
        self._selection_changed()
        self._refinement_changed()

    def selected_indices(self):
        return tuple(index for index in range(self.bodies.count())
                     if self.bodies.item(index).checkState() == QtCore.Qt.Checked)

    def options(self):
        return dict(format_name=self.format.currentData(), separate=self.structure.currentData(),
                    deviation=self.deviation.value(), normal_angle=self.angle.value())

    def _selection_changed(self):
        self.buttons.button(QtWidgets.QDialogButtonBox.Save).setEnabled(bool(self.selected_indices()))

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
    dialog = MeshExportDialog(names, indices, owner.window)
    if dialog.exec() != QtWidgets.QDialog.Accepted:
        return
    selected, options = dialog.selected_indices(), dialog.options()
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
        save_mesh(part, path, selected, names=names, colors=colors, **options)
        owner.window.statusBar().showMessage(f'Exported {len(outputs)} mesh file(s).', 5000)
    except (ValueError, OSError, RuntimeError) as exc:
        QtWidgets.QMessageBox.warning(owner.window, 'Save As Mesh', str(exc))
