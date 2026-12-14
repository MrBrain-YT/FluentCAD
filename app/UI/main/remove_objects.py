"""Browser and canvas entry points for non-destructive Timeline Remove."""

from UI.model.component_graph import root_body_sources
from UI.model.remove_objects import prepare_removal


def selected_root_bodies(browser, key):
    selection = set(browser.selected_object_keys())
    targets = selection if key in selection else {key}
    if not targets or any(kind != 'body' for kind, _ in targets):
        raise ValueError('Select only root bodies for Remove.')
    return tuple(sorted(index for _, index in targets))


def can_remove_bodies(manager, browser, key):
    try:
        return can_remove_indices(manager, selected_root_bodies(browser, key))
    except ValueError:
        return False


def can_remove_indices(manager, indices):
    if manager.parametric_graph is None or manager.active_component_occurrence is not None:
        return False
    try:
        root_body_sources(manager.parametric_graph, indices, action='Remove')
    except ValueError:
        return False
    return True


def remove_from_model(owner, *, key=None, occurrence=None, indices=()):
    manager = owner.action_manager
    if manager.parametric_graph is None or not owner._direct_model_allowed():
        return False
    if manager.active_component_occurrence is not None:
        owner.report_status('Activate Root before using Remove.')
        return False
    try:
        if key is not None:
            indices = selected_root_bodies(owner.model_browser, key)
        candidate = prepare_removal(manager.parametric_graph, indices=indices, occurrence=occurrence)
        manager.install_parametric_graph(candidate, allow_empty=True, preserve_camera=True)
    except (ValueError, RuntimeError) as exc:
        owner.report_status(str(exc))
        return False
    return True
