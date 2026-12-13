"""Rebind a changing offset corner style by exact boundary provenance."""
import json

from UI.model.sketch_offset import offset_curve_id


def _without_join_fragments(profile_key, offset_id):
    """Core parent tokens, including holes and signs, remain authoritative."""
    if not isinstance(profile_key, str):
        return None
    try:
        ring, sides = json.loads(profile_key)
        stable = []
        has_core = False
        for token in ring:
            label = json.loads(token)
            if (isinstance(label, list) and len(label) == 2 and label[0] == 'linked'
                    and offset_curve_id(label[1]) == offset_id):
                if not label[1].endswith(':0'):
                    continue
                has_core = True
            stable.append(token)
        return (tuple(stable), json.dumps(sides, separators=(',', ':'))) if has_core else None
    except (TypeError, ValueError):
        return None


def _profile_selections(feature, sketch_id):
    args = feature.parameters
    if feature.kind == 'loft':
        return [section for section in args.get('sections', ()) if section.get('sketch_id') == sketch_id]
    if feature.kind == 'extrude' and any('sketch_id' in item for item in args.get('profiles', ())):
        return [item for item in args['profiles'] if item.get('sketch_id') == sketch_id]
    if feature.input_id != sketch_id:
        return []
    if feature.kind == 'sweep':
        return [args]
    if feature.kind in ('extrude', 'revolve') and not ('curves' in args or 'profile_faces' in args):
        return args.get('profiles', [args])
    return []


def rejoin_offset_graph(graph, sketch_id, params, offset_id):
    """Allow explicit connector-only changes without switching selected regions."""
    from dataclasses import replace
    from UI.model.feature_graph import FeatureGraph, sketch_profile_index

    features = list(graph.features)
    step = next(i for i, feature in enumerate(features) if feature.id == sketch_id)
    features[step] = replace(features[step], parameters=params)
    prefix = FeatureGraph(features[:step + 1], graph.parameters, previous=graph)
    before, after = graph.results[sketch_id], prefix.results[sketch_id]
    by_core = {}
    for index, key in enumerate(after.profile_keys):
        core = _without_join_fragments(key, offset_id)
        if core is not None:
            by_core.setdefault(core, []).append(index)
    old_core = {}
    for key in before.profile_keys:
        core = _without_join_fragments(key, offset_id)
        if core is not None:
            old_core[core] = old_core.get(core, 0) + 1

    for feature in features[step + 1:]:
        for selection in _profile_selections(feature, sketch_id):
            old_index = sketch_profile_index(before, selection)
            key = before.profile_keys[old_index]
            if key is not None and key in after.profile_keys:
                new_index = after.profile_keys.index(key)
            else:
                core = _without_join_fragments(key, offset_id)
                matches = by_core.get(core, [])
                if old_core.get(core, 0) != 1 or len(matches) != 1:
                    raise ValueError('The corner style would make a downstream profile missing or ambiguous.')
                new_index = matches[0]
            selection['profile_key'] = after.profile_keys[new_index]
            selection['profile_index'] = new_index
            selection['profile_count'] = len(after.profiles)
    return FeatureGraph(features, graph.parameters, previous=prefix)
