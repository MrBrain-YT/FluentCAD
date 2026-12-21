"""Browser commands for named, undoable document mesh organization."""
from PySide6 import QtWidgets

from UI.main.mesh_publication import publish_mesh_collection
from UI.main.model_change_review import review_hosted_model_change
from UI.model.mesh_collection_edits import duplicate_meshes, remove_meshes, rename_mesh, selected_meshes


def edit_mesh_collection(owner, identities, operation):
    if not owner._direct_model_allowed():
        return False
    scene, manager = owner.mesh_scene, owner.action_manager
    original = scene.meshes
    document = getattr(getattr(owner, 'documents', None), 'current', None)
    tr = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)

    def current():
        return (owner.action_manager is manager and owner.mesh_scene is scene and scene.meshes is original
                and getattr(getattr(owner, 'documents', None), 'current', None) is document
                and owner._direct_model_allowed())

    try:
        before, sources = selected_meshes(original, identities)
        if operation == 'rename':
            if len(sources) != 1:
                raise ValueError('Select exactly one mesh to rename.')
            source = sources[0]
            text, accepted = owner.panel_inputs.getText(owner.window, tr('Rename Mesh'), tr('Name'), text=source.name)
            if not accepted:
                return False
            candidate = rename_mesh(before, source.identity, text)
            label = 'Rename Mesh'
        elif operation == 'duplicate':
            candidate = duplicate_meshes(before, identities, suffix=tr('Copy'))
            label = 'Duplicate Mesh'
        elif operation == 'remove':
            candidate = remove_meshes(before, identities)
            label = 'Remove Mesh'
            confirmation = review_hosted_model_change(owner, identity='removeMeshBodiesReview', title=tr(label),
                prompt=tr('Remove the selected mesh bodies from this document?'),
                explanation=tr('The source files are not changed. Undo Mesh Change restores the bodies.'),
                details=(tr('Mesh bodies'), tuple(mesh.name for mesh in sources)), action=tr('Remove'))
            if confirmation is None:
                confirmation = QtWidgets.QMessageBox.question(
                    owner.window, tr(label), tr('Remove the selected mesh bodies from this document?'),
                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.Cancel,
                    QtWidgets.QMessageBox.Cancel) == QtWidgets.QMessageBox.Yes
            if confirmation is not True:
                return False
        else:
            raise ValueError('Unknown mesh organization command.')
        if not current():
            raise ValueError('The mesh collection or current document changed; no mesh change was applied.')
        if candidate is before:
            return False

        def draw():
            manager.refresh_camera_clipping()
            owner.plotter.render()

        publish_mesh_collection(owner, scene, before, candidate, display=draw,
                                append_only=operation == 'duplicate', label=label)
    except (ValueError, RuntimeError) as exc:
        owner.report_status(tr(str(exc)))
        return False
    if (documents := getattr(owner, 'documents', None)) is not None:
        documents.refresh()
    owner.report_status(tr('Mesh collection updated.'))
    return True
