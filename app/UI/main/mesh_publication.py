"""One viewport/Browser commit boundary for mesh collection mutations."""

from UI.main.document_edit_adapter import recorded_edit
from UI.main.model_browser import ModelBrowser
from UI.model.document_mesh import mesh_document


def publish_mesh_collection(owner, scene, before, items, *, display=None, append_only=False,
                            visibility_only=False, label='Edit mesh collection', record=True):
    """Publish immutable mesh and Browser lists together or leave both intact."""
    if owner.mesh_scene is not scene or scene.meshes is not before:
        raise ValueError('The mesh collection changed; the operation was not applied.')
    after = mesh_document(items)
    browser = owner.model_browser
    if append_only and (len(after) < len(before)
                        or any(a is not b for a, b in zip(after, before))):
        raise ValueError('The reviewed mesh collection is no longer an append.')
    if visibility_only and (len(after) != len(before) or any(
            a.identity != b.identity or a.name != b.name or a.geometry is not b.geometry
            or a.face_groups != b.face_groups for a, b in zip(before, after))):
        raise ValueError('The reviewed change also modifies mesh geometry or metadata.')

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
        browser.tree_changed.emit()

    if record:
        recorded_edit(owner, label, commit)
    else:
        commit()
