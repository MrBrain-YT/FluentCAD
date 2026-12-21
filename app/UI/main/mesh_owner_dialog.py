"""Review a mesh ownership change without changing its world placement."""
from PySide6 import QtCore, QtWidgets

from UI.main.mesh_publication import publish_mesh_collection
from UI.model.mesh_component_document import MeshComponentFrames, plan_mesh_reassignment, project_mesh


class MeshOwnerDialog(QtWidgets.QDialog):
    def __init__(self, names, current_owner, targets, parent, translate):
        super().__init__(parent)
        self.setWindowTitle(translate('Move Mesh to Component'))
        self.setObjectName('meshOwnerDialog')
        form = QtWidgets.QFormLayout(self)
        source = QtWidgets.QLabel(translate('Mesh bodies: {names}').format(names=', '.join(names)), self)
        source.setTextFormat(QtCore.Qt.PlainText)
        source.setWordWrap(True)
        form.addRow(source)
        self.destination = QtWidgets.QComboBox(self)
        self.destination.setObjectName('mesh-owner-destination')
        self.destination.addItem(translate('Root'), None)
        for label, identity in targets:
            self.destination.addItem(label, identity)
        self.destination.setCurrentIndex(max(0, self.destination.findData(current_owner)))
        form.addRow(translate('Destination component'), self.destination)
        note = QtWidgets.QLabel(translate('The selected meshes stay in place and follow their new component after this change.'), self)
        note.setWordWrap(True)
        form.addRow(note)
        self.buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        form.addRow(self.buttons)


def move_meshes_to_component(owner, identities):
    if not owner._direct_model_allowed():
        return False
    manager, scene = owner.action_manager, owner.mesh_scene
    before, graph = scene.meshes, manager.parametric_graph
    tab = getattr(getattr(owner, 'documents', None), 'current', None)
    revision = graph.to_data() if graph is not None else None
    ids = frozenset(identities)
    sources = tuple(mesh for mesh in before if mesh.identity in ids)
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    if not sources or len(sources) != len(ids):
        owner.report_status(tr('One of the selected mesh bodies no longer exists.'))
        return False
    frames = MeshComponentFrames(graph)
    try:
        # A lost or ambiguous frame must not be replaced by its old pose.
        for mesh in sources:
            project_mesh(mesh, frames).world_edit_input()
    except ValueError as exc:
        owner.report_status(tr(str(exc)))
        return False
    labels = sorted((name.casefold(), identity, name) for identity, name in frames.eligible.items()
                    if frames.resolve(identity) is not None)
    targets = [(f'{index}. {name}', identity) for index, (_, identity, name) in enumerate(labels, 1)]
    if not targets and all(mesh.attachment is None for mesh in sources):
        owner.report_status(tr('Create an independent root component before moving the mesh.'))
        return False
    original_owners = {mesh.attachment.occurrence if mesh.attachment is not None else None for mesh in sources}
    dialog = MeshOwnerDialog(tuple(mesh.name for mesh in sources), next(iter(original_owners)) if len(original_owners) == 1
                             else None, targets, owner.window, tr)
    try:
        if owner.exec_viewport_tool(dialog) != QtWidgets.QDialog.Accepted:
            return False
        if (owner.action_manager is not manager or owner.mesh_scene is not scene or scene.meshes is not before
                or getattr(getattr(owner, 'documents', None), 'current', None) is not tab
                or manager.parametric_graph is not graph or (graph is not None and graph.to_data() != revision)
                or not owner._direct_model_allowed()):
            raise ValueError('The mesh collection or active component changed; no ownership was changed.')
        target = dialog.destination.currentData()
        candidate = plan_mesh_reassignment(before, ids, target, frames)
        if all(a is b for a, b in zip(before, candidate, strict=True)):
            return False

        def draw():
            manager.refresh_camera_clipping()
            owner.plotter.render()

        scene.refresh_component_frames(graph, hidden_owners=owner.model_browser.hidden_components)
        publish_mesh_collection(owner, scene, before, candidate, display=draw, label='Move Mesh to Component')
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    finally:
        dialog.deleteLater()
    if (documents := getattr(owner, 'documents', None)) is not None:
        documents.refresh()
    owner.report_status(tr('Updated the mesh owner without moving the selected geometry.'))
    return True
