"""Delete explicitly selected solid face treatments from the live viewport."""
from numbers import Integral
from functools import partial

from UI.model.ModelConverter import CAD_SOURCE
from UI.main.heal_process import HealStopped, remove_in_worker
from UI.model.delete_face_heal import MAX_HEAL_FACES, heal_executor
from UI.model.freeform_skin import SKINS
from UI.model.removal_selection import removal_choices
from UI.model.remove_detail_history import prepare_detail_removal
from UI.model.remove_modeled_thread import thread_review_scope
from UI.model.replace_spline_cap import SPLINE_CAP_REPLACEMENT
from UI.model.smart_delete_faces import UnsupportedSelection, prepare_face_delete


_BUSY = 'Activate Root and finish the current operation before editing faces.'
_SELECT = 'Select faces to remove and leave the supporting faces of the solid unselected.'
_EDGE_PICK = 'Selection includes an edge or vertex. Click inside the face or use Face Priority.'
_STALE = 'The selected faces changed. Select them again.'
_FAILED = 'Could not heal the selected faces safely. The model was left unchanged.'
_DONE = 'Selected faces deleted and the body healed.'


def _busy(owner, manager):
    return (manager.sketch_editing or manager.pending_sketch or not manager.scene_selection_enabled()
            or manager.active_component_occurrence is not None or manager.active_tool is not None
            or manager.sketch_modifier is not None
            or getattr(manager, 'viewport_navigation_mode', None)
            or getattr(owner, 'timeline_preview', None) is not None
            or getattr(owner, 'active_operation_dialog', None) is not None
            or getattr(getattr(owner, 'panel_inputs', None), 'active_dialog', None) is not None)


def _selection(manager):
    project = manager.project_selection
    if (manager.selected_edge_indices or manager.selected_vertices or manager.selected_scene_actors
            or manager.selected_profile_indices or manager.selected_profile_index is not None
            or project.outlines or project.components or project._explicit_body_keys()):
        raise UnsupportedSelection()
    # A single cell pick can supply just the primary ID (including numpy integers).
    # A primary ID cannot silently add to, or replace, a different multi-selection.
    primary = manager.selected_face_id
    ids = manager.selected_face_ids
    if any(not isinstance(i, Integral) or isinstance(i, bool) for i in (primary, *ids)):
        raise UnsupportedSelection()
    if primary < -1 or ids and primary != -1 and primary not in ids:
        raise UnsupportedSelection()
    if not ids and primary >= 0:
        ids = {primary}
    if not 1 <= len(ids) <= MAX_HEAL_FACES:
        raise UnsupportedSelection()
    return tuple(sorted(map(int, ids)))


def _current(owner, manager, graph, part, indices, targets):
    if (owner.action_manager is not manager or manager.current_part is not part or part is None
            or manager.parametric_graph is not graph or graph is not None and graph.latest_solid is not part):
        return False
    actor = manager.plotter.actors.get('main_part')
    if actor is None or not actor.GetVisibility() or not actor.GetPickable():
        return False
    mesh = actor.mapper.dataset
    source = mesh.field_data.get(CAD_SOURCE)
    if (source is None or source.shape != (1,) or int(source[0]) != id(part)
            or not set(indices) <= set(targets) <= manager._face_cache.present_faces(mesh)):
        return False
    highlight = manager.highlight_actor or manager.plotter.actors.get('face_highlight')
    if highlight is not None:
        shown = highlight.GetMapper().GetInput()
        if set(indices) != manager._face_cache.present_faces(shown):
            return False
    _, owners, groups, _ = manager._cached_solid_topology()
    if any(not 0 <= i < len(owners) or owners[i] < 0 for i in targets):
        return False
    if {owners[i] for i in targets} != {owners[i] for i in indices}:
        return False
    browser = getattr(owner, 'model_browser', None)
    for body in {int(owners[i]) for i in indices}:
        if groups[body].issubset(targets):
            raise UnsupportedSelection()
        if body in getattr(browser, 'hidden_bodies', ()):
            return False
        if graph is not None and graph.body_names[graph.latest_solid_id][body] in getattr(browser, 'hidden_body_ids', ()):
            return False
    return True


def _commit(manager, graph, part, candidate, indices):
    # A late scene or Timeline callback can fail after ActionManager has already
    # swapped the solid. Retain the previous undo/redo branch until it returns.
    stacks = manager.graph_undo, manager.graph_redo, manager.undo_stack, manager.redo_stack
    history = [stack.copy() for stack in stacks]
    timeline = manager.timeline
    entries, cursor = timeline.entries, timeline.cursor
    migration = manager.legacy_migration_redo
    marker = manager.marker_edit
    primary = manager.selected_face_id
    selected = manager.selected_face_ids.copy()
    try:
        if graph is None:
            manager.commit_result(candidate, 'Delete Face', {'Faces': len(indices)})
        else:
            manager.install_parametric_graph(candidate, preserve_camera=True)
        # The older cell picker owns a separate actor outside clear_scene_selection.
        if 'face_highlight' in manager.plotter.actors:
            manager.plotter.remove_actor('face_highlight', reset_camera=False)
    except Exception:
        for stack, saved in zip(stacks, history, strict=True):
            stack[:] = saved
        manager.timeline = timeline
        timeline.entries, timeline.cursor = entries, cursor
        manager.legacy_migration_redo = migration
        manager.marker_edit = marker
        manager.parametric_graph = graph
        if manager.current_part is not part:
            manager.current_part = part
            manager.display_result(part, fit_camera=False)
            manager.selected_face_ids.update(selected)
            if selected:
                manager._highlight_selected_faces(primary)
            manager.selected_face_id = primary
        raise


def delete_selected_faces(owner, *, whole=False) -> bool:
    """Resolve the selected detail and commit once, without changing the pick first."""
    manager = owner.action_manager
    if getattr(manager, '_deleting_faces', False) or _busy(owner, manager):
        owner.report_status(_BUSY)
        return False
    manager._deleting_faces = True
    try:
        with thread_review_scope(), heal_executor(partial(remove_in_worker, owner)):
            return _delete_selected_faces(owner, manager, whole)
    finally:
        manager._deleting_faces = False


def _attempts(graph, part, indices, whole):
    """Stop at the first successful plan. Probe the generator at most once."""
    history = graph is not None
    if history and any(step.kind == 'replace_face' and step.parameters.get(SPLINE_CAP_REPLACEMENT)
                       and not step.suppressed for step in graph.features):
        # A later cut can leave a non-planar rim. Prefer the actual original
        # support to a boundary interpolation if this was a replacement cap.
        faces = part.faces()
        if all(faces[i].geom_type in SKINS for i in indices):
            yield indices, prepare_detail_removal
            history = False
    for targets in removal_choices(graph, part, indices, whole=whole):
        yield targets, prepare_face_delete
        # Check the recipe before expanding the selection to a larger cavity.
        if history:
            yield indices, prepare_detail_removal
            history = False
    if history:
        # A fragmented thread can exceed the geometric face limit even
        # though removing its single generating step is still possible.
        yield indices, prepare_detail_removal


def _delete_selected_faces(owner, manager, whole):
    graph, part = manager.parametric_graph, manager.current_part
    marker = manager.marker_edit
    try:
        indices = _selection(manager)
        if not _current(owner, manager, graph, part, indices, indices):
            owner.report_status(_STALE)
            return False
        baseline = graph.to_data() if graph is not None else None

        def current(targets):
            return (manager.marker_edit is marker and not _busy(owner, manager)
                    and _current(owner, manager, graph, part, indices, targets)
                    and indices == _selection(manager) and (graph is None or graph.to_data() == baseline))

        for targets, prepare in _attempts(graph, part, indices, whole):
            if targets != indices and not current(targets):
                owner.report_status(_STALE)
                return False
            try:
                candidate = prepare(graph, part, targets)
            except UnsupportedSelection:
                raise
            except ValueError:
                candidate = None
            if candidate is not None:
                break
            # The worker may have pumped events. Never expand a stale pick.
            if not current(targets):
                owner.report_status(_STALE)
                return False
        else:
            owner.report_status(_FAILED)
            return False
        if not current(targets):
            owner.report_status(_STALE)
            return False
        _commit(manager, graph, part, candidate, targets)
    except HealStopped as exc:
        owner.report_status(str(exc))
        return False
    except UnsupportedSelection:
        owner.report_status(_EDGE_PICK if manager.selected_edge_indices or manager.selected_vertices else _SELECT)
        return False
    except Exception:
        owner.report_status(_FAILED)
        return False
    owner.report_status(_DONE)
    return True
