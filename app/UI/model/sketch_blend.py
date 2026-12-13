"""Associative G1 cubic connector between two native straight sketch lines."""
import numpy as np


def native_blend_support(entity):
    names = entity.get('points', ())
    return (entity.get('type') == 'line' and len(names) == 2
            and all(isinstance(name, str) for name in names) and names[0] != names[1]
            and not entity.get('construction') and not entity.get('centerline'))


def blend_controls(supports, point):
    """Each stored pair is [contact, other]; curve derivatives point along the adjoining originals."""
    a, a_other, b, b_other = [np.asarray(point(name), dtype=float) for pair in supports for name in pair]
    ray_a, ray_b = a - a_other, b - b_other
    chord = b - a
    length, la, lb = map(np.linalg.norm, (chord, ray_a, ray_b))
    if min(length, la, lb) <= 1e-5 or not np.isfinite((length, la, lb)).all():
        raise ValueError('Blend needs two nonzero lines with separated contact ends.')
    along = chord / length
    ray_a, ray_b = ray_a / la, ray_b / lb
    if np.dot(ray_a, along) < -1e-10 or np.dot(ray_b, along) > 1e-10:
        raise ValueError('Choose ends facing the gap: this blend cannot turn back over a source line.')
    # Projection of the cubic along its chord is increasing (middle control
    # increment is >= length / 3), so this exact curve has no loop or cusp.
    handle = length / 3
    return [a, a + ray_a * handle, b + ray_b * handle, b]


def blend_support_indices(entities, supports):
    if (not isinstance(supports, list) or len(supports) != 2
            or any(not isinstance(pair, list) or len(pair) != 2
                   or not all(isinstance(name, str) for name in pair) for pair in supports)):
        raise ValueError('Blend requires two directed pairs of named line endpoints.')
    indices = []
    for pair in supports:
        matches = [i for i, entity in enumerate(entities) if native_blend_support(entity)
                   and frozenset(entity['points']) == frozenset(pair)]
        if len(matches) != 1:
            raise ValueError('Blend source line is missing or ambiguous.')
        indices.append(matches[0])
    if indices[0] == indices[1]:
        raise ValueError('Choose two different straight lines.')
    return indices


def add_line_blend(graph, sketch_id, supports):
    from copy import deepcopy
    feature = next(item for item in graph.features if item.id == sketch_id)
    params = deepcopy(feature.parameters)
    entities = params['entities']
    blend_support_indices(entities, supports)
    from UI.model.sketch_curve_blend import line_blend_pairs
    def pairs(item):
        if item['type'] == 'line_blend':
            return item['supports']
        if item['type'] == 'curve_blend':
            return line_blend_pairs(item['supports'])
        return None

    if any(pairs(item) in (supports, supports[::-1]) for item in entities):
        raise ValueError('A Blend already joins those two ends.')
    entities.append({'type': 'line_blend', 'supports': supports})
    return validate_blend_candidate(graph, sketch_id, params)


def validate_blend_candidate(graph, sketch_id, params):
    from UI.model.feature_graph import FeatureGraph, feature_dependencies

    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    if (candidate.blocked.keys() - graph.blocked.keys()
            or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                   for key, issues in candidate.link_issues.items())):
        raise ValueError('Blend would leave a dependent feature or projected link unresolved.')
    if any(item.id != sketch_id and sketch_id in feature_dependencies(item) for item in graph.features):
        before = graph.results[sketch_id].profile_keys
        after = candidate.results[sketch_id].profile_keys
        if None in before or tuple(after[:len(before)]) != tuple(before):
            raise ValueError('Blend cannot guarantee the identity of existing downstream sketch profiles.')
    return candidate


def _graph_has_sketch_line_blend(graph, *, kind='line_blend'):
    if not isinstance(graph, dict) or not isinstance(graph.get('features'), list):
        return False
    for feature in graph['features']:
        if not isinstance(feature, dict) or feature.get('kind') != 'planar_sketch':
            continue
        params = feature.get('parameters')
        if not isinstance(params, dict) or not isinstance(params.get('entities'), list):
            continue
        if any(isinstance(entity, dict) and entity.get('type') == kind for entity in params['entities']):
            return True
    return False


def has_sketch_line_blend_manifest(manifest):
    """Version-gate associative Blends anywhere a raw .fcad graph can appear."""
    if _graph_has_sketch_line_blend(manifest.get('feature_graph')):
        return True
    history = manifest.get('graph_history')
    if isinstance(history, dict):
        for key in ('undo', 'redo'):
            graphs = history.get(key)
            if isinstance(graphs, list) and any(_graph_has_sketch_line_blend(graph) for graph in graphs):
                return True
    draft = manifest.get('sketch_draft')
    return isinstance(draft, dict) and _graph_has_sketch_line_blend(draft.get('graph'))
