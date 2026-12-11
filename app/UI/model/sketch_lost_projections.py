"""List and transactionally manage unresolved ordinary sketch projections."""
from dataclasses import dataclass

from UI.model.feature_graph import FeatureGraph, feature_dependencies
from UI.model.sketch_links import restore_sketch_geometry


@dataclass(frozen=True)
class LostProjection:
    identifier: str
    kind: str
    source_name: str
    issue: str
    can_relink: bool


def lost_projections(graph, sketch_id):
    if graph is None or sketch_id not in graph.results:
        return ()
    features = {step.id: step for step in graph.features}
    sketch = features.get(sketch_id)
    if sketch is None or sketch.kind != 'planar_sketch':
        return ()
    issues = graph.link_issues.get(sketch_id, {})
    rows = []
    for link in sketch.parameters.get('links', []):
        identifier = link['id']
        if link['operation'] != 'project' or identifier not in issues:
            continue
        source_id = link['source_id']
        source = features.get(source_id)
        if source is not None and (source.suppressed or source_id in graph.blocked):
            continue
        fallback = link.get('fallback', {})
        single = len(fallback.get('edges', ())) + len(fallback.get('points', ())) == 1
        relink = single and link['kind'] in ('edge', 'vertex', 'sketch_curve')
        rows.append(LostProjection(identifier, link['kind'], source.name if source else 'Missing source',
                                   issues[identifier], relink))
    return tuple(rows)


def _current_lost_projection(graph, sketch_id, identifier):
    row = next((item for item in lost_projections(graph, sketch_id) if item.identifier == identifier), None)
    if row is None:
        raise ValueError('That projection is no longer an unresolved reference in this sketch.')
    params = next(step.parameters for step in graph.features if step.id == sketch_id)
    index = next(i for i, link in enumerate(params['links']) if link['id'] == identifier)
    return row, params, index


def _preserve_dependent_profiles(graph, candidate, sketch_id):
    before = graph.results[sketch_id]
    after = candidate.results[sketch_id]
    old, new = before.profile_keys, after.profile_keys
    missing = set(old) - set(new) - {None}

    def unsafe(selector):
        key = selector.get('profile_key')
        if isinstance(key, str):
            return key in missing
        index = selector.get('profile_index', 0)
        return (type(index) is not int or not 0 <= index < min(len(old), len(new))
                or old[index] is None or old[index] != new[index])

    for step in graph.features:
        if sketch_id not in feature_dependencies(step):
            continue
        args = step.parameters
        if step.kind == 'loft':
            selectors = [item for item in args.get('sections', ()) if item.get('sketch_id') == sketch_id]
        elif step.input_id == sketch_id and step.kind in ('extrude', 'revolve', 'sweep') and not (
                'curves' in args or 'profile_faces' in args):
            selectors = args.get('profiles', [args])
        else:
            selectors = ()
        if any(unsafe(selector) for selector in selectors):
            raise ValueError('A downstream feature still needs a profile from this projection.')


def _checked_candidate(graph, sketch_id, identifier, params):
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    if identifier in candidate.link_issues.get(sketch_id, {}):
        raise ValueError('The replacement projection is still unresolved.')
    if (candidate.blocked.keys() - graph.blocked.keys()
            or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                   for key, issues in candidate.link_issues.items())):
        raise ValueError('A dependent feature or projected curve still needs this geometry.')
    _preserve_dependent_profiles(graph, candidate, sketch_id)
    return candidate


def remove_lost_projection(graph, sketch_id, identifier):
    _, params, index = _current_lost_projection(graph, sketch_id, identifier)
    params['links'].pop(index)
    return _checked_candidate(graph, sketch_id, identifier, params)


def relink_lost_projection(graph, sketch_id, identifier, replacement, geometry):
    row, params, index = _current_lost_projection(graph, sketch_id, identifier)
    if not row.can_relink:
        raise ValueError('Only a single edge, vertex, or sketch curve can be relinked in this panel.')
    original = params['links'][index]
    if any(replacement.get(field) != original[field] for field in ('id', 'operation', 'kind')):
        raise ValueError('The replacement must match the original projection type and identity.')
    last = restore_sketch_geometry(original['fallback'], graph.results[sketch_id].plane, identifier)
    if (len(last.points) != len(geometry.points) or last.spatial != geometry.spatial
            or [(name, edge.geom_type) for name, edge in last.edges] !=
               [(name, edge.geom_type) for name, edge in geometry.edges]):
        raise ValueError('Choose a replacement with the same curve type and projection topology.')
    fields = ('kind', 'operation', 'source_id', 'body_id', 'reference', 'curve', 'curve_reference')
    if any(item['id'] != identifier and all(item.get(key) == replacement.get(key) for key in fields)
           for item in params['links']):
        raise ValueError('That replacement is already projected into the sketch.')
    params['links'][index] = {**replacement, 'fallback': original['fallback']}
    return _checked_candidate(graph, sketch_id, identifier, params)
