"""Edit the evaluated history at a marker, then replay its saved suffix."""
from copy import deepcopy
from dataclasses import replace

from UI.model.feature_graph import FeatureGraph
from UI.model.remove_objects import stops_solid_history


def editable_prefix(graph: FeatureGraph, step: int) -> FeatureGraph:
    """Return an independent, editable graph containing the first step operations."""
    return graph._prefix(step)


def _continuation(edited, original_ids, source_id):
    """Follow actual stock inputs, never a later independent solid or a sketch support."""
    current = source_id
    for item in edited._features:
        if item.id in original_ids or item.id not in edited.results:
            continue
        if item.parameters.get('base_id', item.input_id) != current:
            continue
        if edited.body_names.get(item.id) or stops_solid_history(item):
            current = item.id
    return current


def _redirect(item, source_id, result_id):
    # Work on the copied suffix. Keep body names, dimension owners and sketch
    # identities intact, including when a reference has a nested local witness.
    pending = [item.parameters]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            for key in ('base_id', 'source_id', 'feature_id'):
                if value.get(key) == source_id:
                    value[key] = result_id
            pending.extend(value.values())
        elif isinstance(value, (tuple, list)):
            pending.extend(value)
    return replace(item, input_id=result_id) if item.input_id == source_id else item


def replay_after_edit(graph: FeatureGraph, step: int, edited: FeatureGraph) -> FeatureGraph:
    """Replace the prefix and retry each saved operation in its original order."""
    if type(step) is not int or not 0 <= step <= len(graph._features):
        raise ValueError('Invalid history marker position.')
    suffix = graph._features[step:]
    source_id = graph.solid_id_at(step)
    if source_id is not None and suffix:
        original_ids = {item.id for item in graph._features[:step]}
        result_id = _continuation(edited, original_ids, source_id)
        if result_id != source_id:
            suffix = tuple(_redirect(item, source_id, result_id) for item in deepcopy(suffix))

    retry = edited._pending_replay | {item.id for item in suffix
                                      if not item.suppressed or item.id in graph._pending_replay}
    candidate = FeatureGraph((*edited._features, *suffix), edited.parameters, previous=edited,
                             design_intent=graph.design_intent, _replay_ids=retry)
    # Existing suppression chains do not become replay failures just because
    # their position is beyond the marker.
    candidate._pending_replay -= {item.id for item in suffix if item.id in graph.blocked
                                  and item.id not in graph._pending_replay
                                  and candidate.blocked.get(item.id) == graph.blocked[item.id]
                                  and item.id not in candidate.replay_errors}
    candidate.inherit_body_materials(graph)
    return candidate
