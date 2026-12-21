"""A reviewed Boolean command for indexed mesh bodies at their displayed poses."""
from uuid import uuid4

from PySide6 import QtCore, QtWidgets

from UI.main.mesh_scene import _stage_mesh_actor
from UI.model.document_mesh import MAX_MESHES, MeshBody
from UI.model.document_mesh_boolean import MAX_BOOLEAN_SOURCE_TRIANGLES, mesh_boolean
from UI.model.document_units import LENGTH_UNITS


_TITLE = 'Boolean Mesh Bodies'
_NAMES = {'union': 'Union', 'subtract': 'Subtract', 'intersect': 'Intersect'}


def available_boolean_meshes(scene):
    return tuple(mesh for mesh in scene.meshes
                 if 4 <= mesh.geometry.triangle_count <= MAX_BOOLEAN_SOURCE_TRIANGLES
                 and (pose := scene.presentation(mesh.identity)) is not None and pose.visible and pose.issue is None)


class MeshBooleanOptions(QtWidgets.QDialog):
    def __init__(self, owner, meshes, selected_ids, text):
        super().__init__(owner.window)
        self.setObjectName('meshBooleanOptions')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(text(_TITLE))
        self.text = text
        self.meshes = {mesh.identity: mesh for mesh in meshes}
        layout = QtWidgets.QFormLayout(self)
        self.target, self.tool = QtWidgets.QComboBox(), QtWidgets.QComboBox()
        self.target.setObjectName('meshBooleanTarget')
        self.tool.setObjectName('meshBooleanTool')
        for index, mesh in enumerate(meshes, start=1):
            label = f'{index}. {mesh.name}'
            self.target.addItem(label, mesh.identity)
            self.tool.addItem(label, mesh.identity)
        self.operation = QtWidgets.QComboBox()
        self.operation.setObjectName('meshBooleanOperation')
        for key, label in _NAMES.items():
            self.operation.addItem(text(label), key)
        self.operation.setCurrentIndex(self.operation.findData('subtract'))
        selected = [mesh.identity for mesh in meshes if mesh.identity in selected_ids]
        if selected:
            self.target.setCurrentIndex(self.target.findData(selected[0]))
        if len(selected) > 1:
            self.tool.setCurrentIndex(self.tool.findData(selected[1]))
        else:
            self.tool.setCurrentIndex(0 if self.target.currentIndex() else 1)
        layout.addRow(text('Target mesh'), self.target)
        layout.addRow(text('Tool mesh'), self.tool)
        layout.addRow(text('Operation'), self.operation)
        self.swap = QtWidgets.QPushButton(text('Swap Target and Tool'))
        self.swap.setAutoDefault(False)
        self.swap.clicked.connect(self.flip)
        layout.addRow(self.swap)
        self.hint = QtWidgets.QLabel()
        self.hint.setTextFormat(QtCore.Qt.PlainText)
        self.hint.setWordWrap(True)
        layout.addRow(self.hint)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(text('Review Boolean'))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addRow(self.buttons)
        for field in (self.target, self.tool, self.operation):
            field.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def flip(self):
        first, second = self.target.currentIndex(), self.tool.currentIndex()
        self.target.setCurrentIndex(second)
        self.tool.setCurrentIndex(first)

    def options(self):
        return self.meshes[self.target.currentData()], self.meshes[self.tool.currentData()], self.operation.currentData()

    def refresh(self):
        left, right, operation = self.options()
        details = {
            'union': 'Join the closed volumes. Disjoint volumes remain separate mesh copies.',
            'subtract': 'Subtract the tool volume from the target. Neither input is changed.',
            'intersect': 'Keep only the shared closed volume. Neither input is changed.',
        }
        note = details[operation] if left is not right else 'Select two different mesh bodies.'
        self.hint.setText(self.text(note))
        self.buttons.button(QtWidgets.QDialogButtonBox.Ok).setEnabled(left is not right)


class MeshBooleanReview(QtWidgets.QDialog):
    def __init__(self, owner, left, right, result, keep_owner, owner_name, text):
        super().__init__(owner.window)
        self.setObjectName('meshBooleanReview')
        self.setProperty('anchorUnderCube', True)
        self.setWindowTitle(text('Review Mesh Boolean'))
        self.setMinimumWidth(310)
        layout = QtWidgets.QFormLayout(self)
        units = owner.action_manager.document_units
        divisor = LENGTH_UNITS[units] ** 3
        layout.addRow(text('Operation'), self._label(text(_NAMES[result.operation])))
        for title, name, volume in (
                ('Target mesh', left.name, result.left_volume), ('Tool mesh', right.name, result.right_volume),
                ('Shared volume', None, result.overlap_volume), ('Output volume', None, result.output_volume)):
            measure = f'{volume / divisor:.7g} {units}³'
            layout.addRow(text(title), self._label(measure if name is None else f'{name} · {measure}'))
        self.outputs = QtWidgets.QListWidget()
        self.outputs.setAccessibleName(text('Boolean output bodies'))
        self.outputs.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        for i, part in enumerate(result.parts, start=1):
            item = text('Copy {index}: {count} triangles · {volume:.7g} {units}³').format(
                index=i, count=part.geometry.triangle_count, volume=part.volume / divisor, units=units)
            self.outputs.addItem(item)
        self.outputs.setMaximumHeight(min(195, self.outputs.sizeHintForRow(0) * (1 + len(result.parts))))
        layout.addRow(self.outputs)
        ownership = (text('The new mesh bodies follow component {name}.').format(name=owner_name)
                     if keep_owner else text('New mesh bodies are added at the document root.'))
        layout.addRow(self._label(ownership))
        layout.addRow(self._label(text('The original meshes are kept. Output face groups follow the new Boolean faces.')))
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Cancel)
        self.create = buttons.addButton(text('Create Boolean Mesh Copies'), QtWidgets.QDialogButtonBox.AcceptRole)
        self.create.setAutoDefault(False)
        buttons.button(QtWidgets.QDialogButtonBox.Cancel).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    @staticmethod
    def _label(value):
        label = QtWidgets.QLabel(value)
        label.setTextFormat(QtCore.Qt.PlainText)
        label.setWordWrap(True)
        return label


class _Preview:
    def __init__(self, plotter):
        self.plotter = plotter
        self.actors = []

    def show(self, parts):
        for part in parts:
            identity = uuid4().hex
            mesh = MeshBody(identity, 'Boolean preview', part.geometry, face_groups=part.face_groups)
            actor = _stage_mesh_actor(mesh, group_colors=False)
            actor.prop.color = '#5fd2e8'
            actor.prop.opacity = .58
            actor.prop.show_edges = True
            actor.SetUseBounds(False)
            actor.SetVisibility(True)
            key = f'mesh-boolean-preview-{identity}'
            self.actors.append((key, actor))
            self.plotter.add_actor(actor, name=key, pickable=False, reset_camera=False, render=False)
        self.plotter.render()

    def close(self):
        for key, actor in self.actors:
            if self.plotter.renderer.actors.get(key) is actor:
                self.plotter.remove_actor(actor, reset_camera=False, render=False)
        self.actors.clear()
        if not getattr(self.plotter, '_closed', False):
            self.plotter.render()


def run_mesh_boolean(commands):
    owner = commands.owner
    if not owner._direct_model_allowed():
        return False
    scene, manager, plotter = owner.mesh_scene, owner.action_manager, owner.plotter
    before, graph, units = scene.meshes, manager.parametric_graph, manager.document_units
    document = getattr(getattr(owner, 'documents', None), 'current', None)
    revision = graph.to_data() if graph is not None else None
    options = available_boolean_meshes(scene)
    text = commands.text
    if len(options) < 2:
        owner.report_status(text('Show two closed mesh bodies with up to 800 triangles each.'))
        return False
    if len(before) >= MAX_MESHES:
        owner.report_status(text('The document mesh limit has been reached.'))
        return False
    witnesses = {mesh.identity: scene.presentation(mesh.identity) for mesh in options}

    def current(*meshes):
        return (owner.action_manager is manager and owner.mesh_scene is scene and owner.plotter is plotter
                and getattr(getattr(owner, 'documents', None), 'current', None) is document
                and manager.parametric_graph is graph and manager.document_units == units and scene.meshes is before
                and (graph is None or graph.to_data() == revision)
                and all(scene.presentation(mesh.identity) == witnesses[mesh.identity] for mesh in meshes))

    preview = _Preview(plotter)
    try:
        try:
            dialog = MeshBooleanOptions(owner, options, commands.selected_ids(), text)
            try:
                if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted:
                    return False
                target, tool, operation = dialog.options()
            finally:
                dialog.deleteLater()
            if not current(target, tool):
                raise ValueError('The Boolean inputs changed. Open the mesh Boolean again.')
            target_projection, left = commands.world_edit_source(scene, target)
            _, right = commands.world_edit_source(scene, tool)
            result = commands.run_mesh_task(_TITLE, 'Verifying Boolean mesh geometry…',
                                            lambda stopped: mesh_boolean(left, right, operation, cancelled=stopped))
            if result is None:
                return False
            if len(before) + len(result.parts) > MAX_MESHES:
                raise ValueError('The document mesh limit has been reached.')
            if not current(target, tool):
                raise ValueError('The Boolean inputs changed. Open the mesh Boolean again.')
            target_id = target.attachment.occurrence if target.attachment is not None else None
            tool_id = tool.attachment.occurrence if tool.attachment is not None else None
            common = target_id is not None and target_id == tool_id
            label = None
            if common:
                from UI.model.mesh_component_document import MeshComponentFrames
                label = MeshComponentFrames(graph).owners.get(target_id)
                if label is None:
                    raise ValueError('The mesh owner or its rigid frame is no longer available.')
            preview.show(result.parts)
            review = MeshBooleanReview(owner, target, tool, result, common, label, text)
            try:
                if owner.exec_viewport_tool(review) != QtWidgets.QDialog.Accepted:
                    return False
            finally:
                review.deleteLater()
        finally:
            preview.close()
        if not current(target, tool) or not owner._direct_model_allowed():
            raise ValueError('The Boolean inputs changed. Open the mesh Boolean again.')
        names = {'union': 'Mesh union', 'subtract': 'Mesh subtraction', 'intersect': 'Mesh intersection'}
        assets = tuple((part.geometry, names[operation], part.face_groups) for part in result.parts)
        commands.append_copies(scene, before, target.name, assets, projection=target_projection if common else None)
    except (ValueError, RuntimeError) as exc:
        owner.report_status(text(str(exc)))
        return False
    owner.report_status(text('Created {count} Boolean mesh copies. Originals were unchanged.').format(
        count=len(result.parts)))
    return True
