"""Keep the document separate from the editable prefix at the history marker."""
from dataclasses import dataclass

from UI.model.feature_graph import FeatureGraph


@dataclass(frozen=True)
class MarkerEdit:
    graph: FeatureGraph
    step: int
    prefix: FeatureGraph
    # An editor may temporarily roll farther back to isolate one feature.
    resume_step: int | None = None


def marker_after_change(previous, step, graph):
    """Keep the first unplayed operation on the right, even across undo/redo."""
    # Read IDs only. The public features property deep-copies all sketch data.
    future = previous._features[step:]
    if not future:
        return None
    positions = {feature.id: index for index, feature in enumerate(graph._features)}
    for feature in future:
        if feature.id in positions:
            row = positions[feature.id]
            return MarkerEdit(graph, row, graph._prefix(row))
    return None


def document_model(manager):
    """Navigation alone must never dirty a document or truncate a saved file."""
    edit = getattr(manager, 'marker_edit', None)
    if edit is not None:
        return edit.graph.latest_solid, edit.graph
    return manager.current_part, manager.parametric_graph


def begin_marker_edit(manager, step, *, resume_step=None):
    from UI.model.history_replay import editable_prefix

    graph = manager.parametric_graph
    if (manager.marker_edit is not None or graph is None or manager.interaction_locked
            or manager.sketch_editing or manager.pending_sketch or manager.selecting_sketch_plane
            or not 0 <= step < len(graph.features)):
        raise ValueError('Choose an earlier history step before editing.')
    prefix = editable_prefix(graph, step)
    edit = MarkerEdit(graph, step, prefix, resume_step)
    manager.marker_edit = edit
    try:
        manager.install_parametric_graph(prefix, record=False, allow_empty=True, preserve_camera=True)
    except Exception:
        manager.marker_edit = None
        raise
    return edit


def leave_marker_edit(manager):
    edit = getattr(manager, 'marker_edit', None)
    if edit is None:
        return False
    if manager.interaction_locked or manager.sketch_editing or manager.selecting_sketch_plane or manager.pending_sketch:
        return False
    manager.marker_edit = None
    try:
        manager.install_parametric_graph(edit.graph, record=False, allow_empty=True, preserve_camera=True)
    except Exception:
        manager.marker_edit = edit
        raise
    return True
