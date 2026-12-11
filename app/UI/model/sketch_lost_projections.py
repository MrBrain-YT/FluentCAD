"""List and transactionally manage unresolved ordinary sketch projections."""
from dataclasses import dataclass

import build123d as cad

from UI.model.feature_graph import FeatureGraph, feature_dependencies, sketch_profile_index
from UI.model.sketch_links import restore_sketch_geometry
from UI.model.sketch_face_relink import rectangular_face_relink_available
from UI.model.sketch_projection_curves import projectable_sketch_curves


@dataclass(frozen=True)
class LostProjection:
    identifier: str
    kind: str
    source_name: str
    issue: str
    can_relink: bool
    can_break: bool = False


def _can_freeze(fallback, linked_edges):
    if not isinstance(fallback, dict) or fallback.get('space', 'sketch') != 'sketch':
        return False
    edges, points = fallback.get('edges', []), fallback.get('points', [])
    if not isinstance(edges, list) or not isinstance(points, list) or len(edges) + len(points) != 1:
        return False
    if points:
        return len(points[0]) == 2
    name = edges[0][0]
    matches = [edge for key, edge in linked_edges if key == name]
    return len(matches) == 1 and matches[0].geom_type in (cad.GeomType.LINE, cad.GeomType.CIRCLE)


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
        relink = (single and link['kind'] in ('edge', 'vertex', 'sketch_curve')
                  or link['kind'] == 'face' and rectangular_face_relink_available(link, graph.results[sketch_id].plane))
        rows.append(LostProjection(identifier, link['kind'], source.name if source else 'Missing source',
                                   issues[identifier], relink,
                                   _can_freeze(fallback, graph.results[sketch_id].linked_edges)))
    return tuple(rows)


def _current_lost_projection(graph, sketch_id, identifier):
    row = next((item for item in lost_projections(graph, sketch_id) if item.identifier == identifier), None)
    if row is None:
        raise ValueError('That projection is no longer an unresolved reference in this sketch.')
    params = next(step.parameters for step in graph.features if step.id == sketch_id)
    index = next(i for i, link in enumerate(params['links']) if link['id'] == identifier)
    return row, params, index


def _dependent_profile_selectors(graph, sketch_id):
    for step in graph.features:
        if sketch_id not in feature_dependencies(step):
            continue
        args = step.parameters
        if step.kind == 'loft':
            yield from (item for item in args.get('sections', ()) if item.get('sketch_id') == sketch_id)
        elif step.input_id == sketch_id and step.kind in ('extrude', 'revolve', 'sweep') and not (
                'curves' in args or 'profile_faces' in args):
            yield from args.get('profiles', [args])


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

    if any(unsafe(selector) for selector in _dependent_profile_selectors(graph, sketch_id)):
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
        raise ValueError('Relink here requires a single edge, vertex, sketch curve, or compatible rectangular face.')
    original = params['links'][index]
    if any(replacement.get(field) != original[field] for field in ('id', 'operation', 'kind')):
        raise ValueError('The replacement must match the original projection type and identity.')
    last = restore_sketch_geometry(original['fallback'], graph.results[sketch_id].plane, identifier)
    if (len(last.points) != len(geometry.points) or last.spatial != geometry.spatial
            or sorted((name, edge.geom_type.name) for name, edge in last.edges) !=
               sorted((name, edge.geom_type.name) for name, edge in geometry.edges)):
        raise ValueError('Choose a replacement with the same curve type and projection topology.')
    fields = ('kind', 'operation', 'source_id', 'body_id', 'reference', 'curve', 'curve_reference')
    if any(item['id'] != identifier and all(item.get(key) == replacement.get(key) for key in fields)
           for item in params['links']):
        raise ValueError('That replacement is already projected into the sketch.')
    if original['kind'] == 'face':
        from UI.model.sketch_face_relink import is_managed_rectangular_face
        if not is_managed_rectangular_face(replacement):
            raise ValueError('Pick a rectangular face replacement with stable body-local boundary identities.')
    params['links'][index] = {**replacement, 'fallback': original['fallback']}
    candidate = _checked_candidate(graph, sketch_id, identifier, params)
    if original['kind'] == 'face':
        before, after = graph.results[sketch_id], candidate.results[sketch_id]
        for selector in _dependent_profile_selectors(graph, sketch_id):
            old = before.profile_keys[sketch_profile_index(before, selector)]
            new = after.profile_keys[sketch_profile_index(after, selector)]
            if old is None or new != old:
                raise ValueError('The replacement face cannot keep an exact downstream profile identity.')
        for name, _ in last.edges:
            identifier = f'derived:{name}'
            if any(sum(key == identifier for key, _ in projectable_sketch_curves(sketch)) != 1
                   for sketch in (before, after)):
                raise ValueError('The replacement face cannot keep a unique downstream boundary identity.')
    return candidate


def _prove_frozen_profile_geometry(graph, candidate, sketch_id):
    before, after = graph.results[sketch_id], candidate.results[sketch_id]
    checked = set()
    for selector in _dependent_profile_selectors(graph, sketch_id):
        old_index, new_index = sketch_profile_index(before, selector), sketch_profile_index(after, selector)
        old_key, new_key = before.profile_keys[old_index], after.profile_keys[new_index]
        if old_key is None or old_key != new_key:
            raise ValueError('Breaking this link cannot preserve a unique downstream profile identity.')
        pair = old_index, new_index
        if pair in checked:
            continue
        checked.add(pair)
        old, new = before.profiles[old_index], after.profiles[new_index]
        common = old.intersect(new)
        faces = common if isinstance(common, list) else common.faces() if common else ()
        overlap = sum(item.area for item in faces if isinstance(item, cad.Face))
        tolerance = max(1.e-8, old.area * 1.e-8)
        if abs(old.area - new.area) > tolerance or abs(old.area - overlap) > tolerance:
            raise ValueError('Breaking this link would change the geometry of a downstream profile.')


def break_lost_projection(graph, sketch_id, identifier):
    """Keep exactly the last cached planar edge/point under its original record and curve IDs."""
    row, params, index = _current_lost_projection(graph, sketch_id, identifier)
    if not row.can_break:
        raise ValueError('Break Link here requires one saved planar line, circular curve or point.')
    link = params['links'].pop(index)
    saved = link['fallback']
    before = graph.results[sketch_id]
    geometry = restore_sketch_geometry(saved, before.plane, identifier)
    params.setdefault('detached_links', []).append({'id': identifier, 'geometry': saved})
    candidate = _checked_candidate(graph, sketch_id, identifier, params)
    after = candidate.results[sketch_id]
    # A detached record uses the same codec as the linked fallback. Verify
    # that a downstream source can resolve the original token uniquely both
    # before and after, instead of accidentally binding a coincident edge.
    if geometry.edges:
        name, frozen = geometry.edges[0]
        identity = f'derived:{name}'
        old = [edge for key, edge in projectable_sketch_curves(before) if key == identity]
        new = [edge for key, edge in projectable_sketch_curves(after) if key == identity]
        if (len(old) != 1 or len(new) != 1 or len([key for key, _ in after.detached_edges if key == name]) != 1
                or any(edge.geom_type != frozen.geom_type or abs(edge.length - frozen.length) > 1.e-8
                       or any((edge.position_at(t) - frozen.position_at(t)).length > 1.e-8 for t in (0., .5, 1.))
                       for edge in (*old, *new))):
            raise ValueError('Breaking this link cannot preserve the exact projected curve identity.')
    else:
        if not any((point - geometry.points[0]).length <= 1.e-8 for point in after.detached_points):
            raise ValueError('Could not preserve the last saved projection point.')
    _prove_frozen_profile_geometry(graph, candidate, sketch_id)
    return candidate
