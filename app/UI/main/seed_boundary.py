"""Solid face selection from a seed and explicitly chosen native boundary edges."""
from PySide6 import QtWidgets

from UI.model.seed_boundary import solid_region


def select_seed_boundary(owner):
    manager = owner.action_manager
    if not owner._direct_model_allowed() or not manager.scene_selection_enabled():
        return False
    translate = getattr(getattr(owner, 'shell_language', None), 'text', lambda text: text)
    actor = manager.plotter.actors.get('main_part')
    if (len(manager.selected_face_ids) != 1 or not manager.selected_edge_indices or actor is None
            or not actor.GetVisibility()):
        owner.report_status(translate('Select one solid face and Ctrl-click its boundary edges.'))
        return False
    seed, = manager.selected_face_ids
    part, mesh_input = manager.current_part, actor.mapper.GetInput()
    try:
        faces = solid_region(manager, seed, manager.selected_edge_indices,
                             manager._face_cache.present_faces(actor.mapper.dataset))
    except ValueError as exc:
        owner.report_status(translate(str(exc)))
        return False

    preview = manager._highlight_geometry(manager._face_mesh(faces, actor), '#21b38e', opacity=.48)
    manager.plotter.render()
    dialog = QtWidgets.QDialog(owner.window)
    dialog.setWindowTitle(translate('Seed and Boundary'))
    form = QtWidgets.QVBoxLayout(dialog)
    summary = translate('Faces inside boundary: {count}').format(count=len(faces))
    form.addWidget(QtWidgets.QLabel(summary))
    buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
    buttons.button(QtWidgets.QDialogButtonBox.Ok).setText(translate('Select Faces'))
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    form.addWidget(buttons)
    try:
        confirmed = owner.panel_inputs.exec_dialog(dialog) == QtWidgets.QDialog.Accepted
    finally:
        manager.highlight_renderer.RemoveActor(preview)
        dialog.deleteLater()
        manager.plotter.render()
    if not confirmed:
        return False
    if (manager.current_part is not part or manager.plotter.actors.get('main_part') is not actor
            or not actor.GetVisibility() or actor.mapper.GetInput() != mesh_input):
        owner.report_status(translate('The visible solid changed before applying the selection.'))
        return False
    manager.clear_scene_selection(render=False)
    manager.selected_face_ids.update(faces)
    manager._highlight_selected_faces(seed)
    manager.project_selection.changed()
    owner.report_status(summary)
    return True
