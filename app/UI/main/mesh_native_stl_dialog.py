"""Review native meshes and save one scoped, model-only STL or 3MF file."""
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from UI.main.export_overwrite_review import review_export_targets
from UI.main.model_change_review import review_hosted_model_change
from UI.model.document_mesh_stl import prepare_placed_stl, save_native_stl
from UI.model.document_mesh_3mf import prepare_placed_3mf, save_native_3mf
from UI.model.mesh_component_document import MeshComponentFrames


class MeshNativeSTLOptions(QtWidgets.QDialog):
    def __init__(self, owner, entries, selected, frames, text, *, three_mf=False):
        super().__init__(owner.window)
        self.setObjectName('meshNative3MFOptions' if three_mf else 'meshNativeSTLOptions')
        self.setWindowTitle(text('Export Mesh Bodies as 3MF' if three_mf else 'Export Mesh Bodies as STL'))
        self.setProperty('anchorUnderCube', True)
        self.frames = frames
        self.text = text
        layout = QtWidgets.QVBoxLayout(self)
        self.meshes = QtWidgets.QListWidget(self)
        self.meshes.setAccessibleName(text('Mesh bodies to export'))
        self.meshes.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        for mesh, visible in entries:
            label = text('{name} · {count} triangles').format(name=mesh.name, count=mesh.geometry.triangle_count)
            row = QtWidgets.QListWidgetItem(label, self.meshes)
            row.setData(QtCore.Qt.UserRole, mesh)
            row.setCheckState(QtCore.Qt.Checked if (mesh.identity in selected if selected else visible)
                              else QtCore.Qt.Unchecked)
        layout.addWidget(self.meshes)
        form = QtWidgets.QFormLayout()
        self.encoding = QtWidgets.QComboBox(self)
        if three_mf:
            self.encoding.addItem(text('Color by face group'), True)
            self.encoding.addItem(text('Geometry only'), False)
        else:
            self.encoding.addItem(text('STL Binary'), False)
            self.encoding.addItem(text('STL ASCII'), True)
        form.addRow(text('Format'), self.encoding)
        self.coordinates = QtWidgets.QComboBox(self)
        form.addRow(text('Coordinate system'), self.coordinates)
        note = ('3MF keeps the selected parts and coordinates. No printer profile or toolpath is saved.' if three_mf else
                'STL has no units or face groups. All coordinates are written in millimeters.')
        self.note = QtWidgets.QLabel(text(note), self)
        self.note.setWordWrap(True)
        form.addRow(self.note)
        layout.addLayout(form)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.meshes.itemChanged.connect(self.refresh)
        self.refresh()

    def checked(self):
        for i in range(self.meshes.count()):
            row = self.meshes.item(i)
            if row.checkState() == QtCore.Qt.Checked:
                yield row.data(QtCore.Qt.UserRole)

    def refresh(self):
        prior = self.coordinates.currentData()
        self.coordinates.clear()
        self.coordinates.addItem(self.text('World coordinates'), None)
        chosen = tuple(self.checked())
        owner_ids = {mesh.attachment.occurrence if mesh.attachment is not None else None for mesh in chosen}
        if len(owner_ids) == 1 and (identity := next(iter(owner_ids))) is not None and self.frames.resolve(identity):
            name = self.frames.owners[identity]
            self.coordinates.addItem(self.text('Component axes: {name}').format(name=name), identity)
        self.coordinates.setCurrentIndex(max(0, self.coordinates.findData(prior)))
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(bool(chosen))


def export_native_stl(commands, *, three_mf=False):
    owner = commands.owner
    scene, manager = owner.mesh_scene, owner.action_manager
    meshes, graph = scene.meshes, manager.parametric_graph
    original = getattr(getattr(owner, 'documents', None), 'current', None)
    revision = graph.to_data() if graph is not None else None
    text = commands.text
    title = 'Export Mesh Bodies as 3MF' if three_mf else 'Export Mesh Bodies as STL'
    if not owner._direct_model_allowed():
        return False

    candidates = {mesh.identity: pose for mesh in meshes
                  if (pose := scene.presentation(mesh.identity)) is not None and pose.issue is None}
    entries = tuple((mesh, candidates[mesh.identity].visible) for mesh in meshes if mesh.identity in candidates)
    if not entries:
        owner.report_status(text('No mesh bodies can be exported from the current model.'))
        return False
    frames = MeshComponentFrames(graph)

    def keep_current(selected):
        if (owner.mesh_scene is not scene or owner.action_manager is not manager or scene.meshes is not meshes
                or manager.parametric_graph is not graph or (graph is not None and graph.to_data() != revision)
                or getattr(getattr(owner, 'documents', None), 'current', None) is not original
                or not owner._direct_model_allowed()
                or any(scene.presentation(mesh.identity) != candidates.get(mesh.identity) for mesh in selected)):
            raise ValueError('The mesh selection or position changed. Open the export again.')

    options = MeshNativeSTLOptions(owner, entries, commands.selected_ids(), frames, text, three_mf=three_mf)
    try:
        try:
            if owner.exec_viewport_tool(options) != QtWidgets.QDialog.Accepted:
                return False
            chosen = tuple(options.checked())
            if not chosen:
                return False
            frame_id = options.coordinates.currentData()
            enabled = options.encoding.currentData()
        finally:
            options.deleteLater()
        keep_current(chosen)
        frame = frames.resolve(frame_id) if frame_id is not None else None
        if frame_id is not None and (frame is None or any(
                mesh.attachment is None or mesh.attachment.occurrence != frame_id for mesh in chosen)):
            raise ValueError('Choose meshes with one common component to use its coordinate system.')

        if three_mf:
            prepared = commands.run_mesh_task(title, 'Checking 3MF shell topology…', lambda stopped:
                prepare_placed_3mf(chosen, frames, local_owner=frame_id, include_groups=enabled, cancelled=stopped))
        else:
            prepared = commands.run_mesh_task(title, 'Checking exported STL triangles…', lambda stopped:
                prepare_placed_stl(chosen, frames, local_owner=frame_id, ascii_mode=enabled, cancelled=stopped))
        if prepared is None:
            return False
        keep_current(chosen)
        summary = text('{count} triangles from {bodies} mesh bodies.').format(
            count=prepared.triangle_count, bodies=len(chosen))
        axes = (text('World coordinates') if frame_id is None else
                text('Component axes: {name}').format(name=frames.owners[frame_id]))
        if three_mf:
            detail = text('{axes}. Painted groups: {groups}. Face windings corrected in the file: {flips}.').format(
                axes=axes, groups=prepared.painted_groups, flips=prepared.flipped_faces)
        else:
            detail = text('{axes}. Maximum STL rounding: {value:.6g} mm.').format(
                axes=axes, value=prepared.max_quantization_mm)
        review_name = 'meshNative3MFReview' if three_mf else 'meshNativeSTLReview'
        if review_hosted_model_change(owner, identity=review_name, title=title, prompt=summary,
                                      explanation=detail, action='Choose File', project_review=True,
                                      details=('Mesh bodies', [mesh.name for mesh in chosen])) is not True:
            return False
        keep_current(chosen)
        filter_name = '3MF model (*.3mf)' if three_mf else 'STL mesh (*.stl)'
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(
            owner.window, text(title), '', text(filter_name),
            options=QtWidgets.QFileDialog.Option.DontConfirmOverwrite)
        if not filename:
            return False
        path = Path(filename).absolute()
        extension = '.3mf' if three_mf else '.stl'
        if path.suffix.casefold() != extension:
            path = path.with_suffix(extension)
        keep_current(chosen)
        unchanged = review_export_targets(owner, (path,), identity='native3MFOverwriteReview' if three_mf else 'nativeSTLOverwriteReview',
                                          title='Replace mesh files?', prompt='Replace these existing mesh files?',
                                          translate=text)
        if unchanged is None:
            return False

        def before_replace():
            keep_current(chosen)
            unchanged()

        save = save_native_3mf if three_mf else save_native_stl
        result = save(path, prepared, before_replace=before_replace)
    except (ValueError, RuntimeError, OSError) as exc:
        owner.report_status(text(str(exc)))
        return False
    owner.report_status(text('Exported mesh (millimeters): {name}').format(name=result.name))
    return True
