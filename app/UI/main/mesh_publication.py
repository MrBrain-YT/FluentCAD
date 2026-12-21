"""One viewport/Browser commit boundary for mesh collection mutations."""

from UI.main.model_browser import ModelBrowser
from UI.model.document_mesh import mesh_document


def publish_mesh_collection(owner, scene, before, items, *, display=None, append_only=False,
                            visibility_only=False, label='Edit mesh collection', record_history=True):
    """Publish immutable mesh and Browser lists together or leave both intact."""
    if owner.mesh_scene is not scene or scene.meshes is not before:
        raise ValueError(f'{label}: the mesh collection changed; the operation was not applied.')
    if record_history and scene.history.applying:
        raise RuntimeError('Cannot publish a new mesh edit while restoring another.')
    after = mesh_document(items)
    browser = owner.model_browser
    if append_only and (len(after) < len(before)
                        or any(a is not b for a, b in zip(after, before))):
        raise ValueError('The reviewed mesh collection is no longer an append.')
    if visibility_only and (len(after) != len(before) or any(
            a.identity != b.identity or a.name != b.name or a.geometry is not b.geometry
            or a.face_groups != b.face_groups or a.attachment != b.attachment for a, b in zip(before, after))):
        raise ValueError('The reviewed change also modifies mesh geometry or metadata.')

    if record_history and not visibility_only:
        original = {item.identity: item for item in before}
        for item in after:
            prior = original.get(item.identity)
            if (item.attachment is not None and (prior is None or prior.attachment != item.attachment
                                                 or prior.geometry is not item.geometry)):
                scene.validate_authored_placement(item)

    def draw():
        if display is not None:
            display()

    def publish_scene():
        edit_rows = (browser.append_mesh_rows_transaction(before, after[len(before):]) if append_only
                     else browser.replace_mesh_rows_transaction(before, after))
        with edit_rows:
            draw()

    def commit():
        if not isinstance(browser, ModelBrowser):
            def update_embedded():
                try:
                    browser.set_mesh_rows(after)
                    draw()
                except Exception:
                    browser.set_mesh_rows(before)
                    raise
            scene.install(after, display=update_embedded)
            return
        if visibility_only:
            # Include the renderer staging step in the checkbox rollback:
            # unlike other edits, Qt has already modified the clicked row.
            with browser.mesh_visibility_rows_transaction(before, after):
                scene.install(after, display=draw)
        else:
            scene.install(after, display=publish_scene)

    commit()
    if record_history:
        scene.history.record(before, after, label)
    if isinstance(browser, ModelBrowser):
        manager = getattr(owner, 'action_manager', None)
        if manager is not None:
            manager.project_selection.mesh_scene = scene
            manager.project_selection.prune_mesh_selection()
        browser.tree_changed.emit()
    if (commands := getattr(owner, 'mesh_commands', None)) is not None:
        commands.refresh_availability()
