"""List and transactionally manage unresolved sketch projections."""
from copy import deepcopy
from dataclasses import dataclass

import build123d as cad

from UI.model.feature_graph import FeatureGraph, sketch_profile_index
from UI.model.project_to_surface import FACE_PAIR_MODES, SECTION_GROUP_MODES, SKETCH_PAIR_MODES, same_surface_projection, surface_projection_target_id
from UI.model.sketch_association_edit import dependent_profile_selections, unsafe_profile_selection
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
    surface_projection: bool = False


_FREEZABLE_EXACT_CURVES = {
    cad.GeomType.LINE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE, cad.GeomType.BEZIER, cad.GeomType.BSPLINE,
}
_MAX_GEOMETRY_PER_RECORD = 64
_MAX_GROUP_GEOMETRY = 256


def _can_freeze(fallback, linked_edges, *, surface_projection):
    expected_space = 'model' if surface_projection else 'sketch'
    if not isinstance(fallback, dict) or fallback.get('space', 'sketch') != expected_space:
        return False
    edges, points = fallback.get('edges', []), fallback.get('points', [])
    if (not isinstance(edges, list) or not isinstance(points, list)
            or not 1 <= len(edges) + len(points) <= _MAX_GEOMETRY_PER_RECORD):
        return False
    if (surface_projection and points
            or any(not isinstance(point, list) or len(point) != 2 for point in points)):
        return False
    for name, _ in edges:
        matches = linked_edges.get(name, ())
        if len(matches) != 1 or matches[0].geom_type not in _FREEZABLE_EXACT_CURVES:
            return False
    return True


def _named_curves(edges):
    result = {}
    for name, edge in edges:
        result.setdefault(name, []).append(edge)
    return result


def lost_projections(graph, sketch_id):
    if graph is None or sketch_id not in graph.results:
        return ()
    features = {step.id: step for step in graph.features}
    sketch = features.get(sketch_id)
    if sketch is None or sketch.kind != 'planar_sketch':
        return ()
    issues = graph.link_issues.get(sketch_id, {})
    rows = []
    linked_edges = _named_curves(graph.results[sketch_id].linked_edges)
    for link in sketch.parameters.get('links', []):
        identifier = link['id']
        if link['operation'] not in ('project', 'project_surface') or identifier not in issues:
            continue
        source = features.get(link['source_id'])
        surface_projection = link['operation'] == 'project_surface'
        parent_ids = [link['source_id']]
        if surface_projection:
            parent_ids.append(surface_projection_target_id(link))
        if any(parent_id in features and (features[parent_id].suppressed or parent_id in graph.blocked)
               for parent_id in parent_ids):
            continue
        fallback = link.get('fallback', {})
        single = len(fallback.get('edges', ())) + len(fallback.get('points', ())) == 1
        relink = (single and link['kind'] in ('edge', 'vertex', 'sketch_curve')
                  or surface_projection and link['direction_mode'] in SECTION_GROUP_MODES
                  or not surface_projection and link['kind'] == 'face'
                  and rectangular_face_relink_available(link, graph.results[sketch_id].plane))
        name = source.name if source else 'Missing source'
        if surface_projection and link['direction_mode'] in (*SKETCH_PAIR_MODES, *FACE_PAIR_MODES):
            other = features.get(parent_ids[1])
            name += ' / ' + (other.name if other else 'Missing source')
        rows.append(LostProjection(identifier, link['kind'], name, issues[identifier], relink,
                                   _can_freeze(fallback, linked_edges, surface_projection=surface_projection),
                                   surface_projection))
    return tuple(rows)


def _current_lost_projections(graph, sketch_id, identifiers):
    identifiers = tuple(identifiers)
    if not identifiers or any(not isinstance(value, str) or not value for value in identifiers):
        raise ValueError('Select at least one unresolved projection.')
    wanted = set(identifiers)
    if len(wanted) != len(identifiers):
        raise ValueError('Select each lost projection only once.')
    rows = {item.identifier: item for item in lost_projections(graph, sketch_id)}
    if wanted - rows.keys():
        raise ValueError('One of these projections is no longer an unresolved reference in this sketch.')
    params = deepcopy(next(step.parameters for step in graph.features if step.id == sketch_id))
    matches = [(rows[link['id']], i) for i, link in enumerate(params['links']) if link['id'] in wanted]
    return matches, params


def _current_lost_projection(graph, sketch_id, identifier):
    matches, params = _current_lost_projections(graph, sketch_id, (identifier,))
    (row, index), = matches
    return row, params, index


def _dependent_profile_selectors(graph, sketch_id):
    return (selection for _, selection in dependent_profile_selections(graph, sketch_id))


def _preserve_dependent_profiles(graph, candidate, sketch_id):
    before, after = graph.results[sketch_id], candidate.results[sketch_id]
    if any(unsafe_profile_selection(before, after, selected)
           for selected in _dependent_profile_selectors(graph, sketch_id)):
        raise ValueError('A downstream feature still needs a profile from this projection.')


def _checked_candidate(graph, sketch_id, identifiers, params):
    candidate = FeatureGraph.from_data(graph.to_data(), previous=graph)
    candidate.edit(sketch_id, parameters=params)
    if set(identifiers).intersection(candidate.link_issues.get(sketch_id, {})):
        raise ValueError('The replacement projection is still unresolved.')
    if (candidate.blocked.keys() - graph.blocked.keys()
            or any(issues.keys() - graph.link_issues.get(key, {}).keys()
                   for key, issues in candidate.link_issues.items())):
        raise ValueError('A dependent feature or projected curve still needs this geometry.')
    _preserve_dependent_profiles(graph, candidate, sketch_id)
    return candidate


def remove_lost_projections(graph, sketch_id, identifiers):
    matches, params = _current_lost_projections(graph, sketch_id, identifiers)
    matched = {row.identifier for row, _ in matches}
    params['links'] = [link for link in params['links'] if link['id'] not in matched]
    return _checked_candidate(graph, sketch_id, matched, params)


def remove_lost_projection(graph, sketch_id, identifier):
    return remove_lost_projections(graph, sketch_id, (identifier,))


def relink_lost_projection(graph, sketch_id, identifier, replacement, geometry):
    row, params, index = _current_lost_projection(graph, sketch_id, identifier)
    if not row.can_relink:
        raise ValueError('Relink here requires a compatible edge, vertex, sketch curve, intersection group or rectangular face.')
    original = params['links'][index]
    if any(replacement.get(field) != original[field] for field in ('id', 'operation', 'kind')):
        raise ValueError('The replacement must match the original projection type and identity.')
    last = restore_sketch_geometry(original['fallback'], graph.results[sketch_id].plane, identifier)
    if (len(last.points) != len(geometry.points) or last.spatial != geometry.spatial
            or sorted((name, edge.geom_type.name, edge.is_closed) for name, edge in last.edges) !=
               sorted((name, edge.geom_type.name, edge.is_closed) for name, edge in geometry.edges)):
        raise ValueError('Choose a replacement with the same curve type and projection topology.')
    fields = ('kind', 'operation', 'source_id', 'body_id', 'reference', 'curve', 'curve_reference')
    if row.surface_projection:
        if any(replacement.get(key) != original.get(key) for key in ('direction_mode', 'vector', 'section_topology')):
            raise ValueError('Relink must keep the original surface projection direction and mode.')
        if replacement.get('section_roles') != original.get('section_roles'):
            raise ValueError('Relink must keep the original round boundary roles and native pieces.')
    if any(item['id'] != identifier and (same_surface_projection(item, replacement) if row.surface_projection
                                          else all(item.get(key) == replacement.get(key) for key in fields))
           for item in params['links']):
        raise ValueError('That replacement is already projected into the sketch.')
    if original['kind'] == 'face' and not row.surface_projection:
        from UI.model.sketch_face_relink import is_managed_rectangular_face
        if not is_managed_rectangular_face(replacement):
            raise ValueError('Pick a rectangular face replacement with stable body-local boundary identities.')
    params['links'][index] = {**replacement, 'fallback': original['fallback']}
    candidate = _checked_candidate(graph, sketch_id, (identifier,), params)
    if original['kind'] == 'face' and not row.surface_projection:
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


def _prove_frozen_curves(before, after, plane, edges):
    from UI.model.sketch_curve_identity import same_native_planar_curve

    old, new = (_named_curves(projectable_sketch_curves(result)) for result in (before, after))
    detached = _named_curves(after.detached_edges)
    cached = _named_curves(before.linked_edges)
    for name, frozen, spatial in edges:
        # Compare model-space curves in the world frame, not the sketch frame.
        frame = cad.Plane.XY if spatial else plane
        identity = f'derived:{name}'
        previous, current = old.get(identity, ()), new.get(identity, ())
        if name in getattr(before, 'unresolved_section_curves', ()):
            # An unresolved native section is still displayed exactly, but is
            # deliberately absent from the model's pickable path catalog.
            previous = cached.get(name, ())
        if (len(previous) != 1 or len(current) != 1 or len(detached.get(name, ())) != 1
                or any(not same_native_planar_curve(edge, frozen, frame) for edge in (*previous, *current))):
            raise ValueError('Breaking this link cannot preserve the exact projected curve identity.')


def break_lost_projections(graph, sketch_id, identifiers):
    """Freeze a group of cached links together with one dependency check."""
    matches, params = _current_lost_projections(graph, sketch_id, identifiers)
    if any(not row.can_break for row, _ in matches):
        raise ValueError('Break Link requires supported saved curves or points for every selected projection.')
    records = [params['links'][i] for _, i in matches]
    size = sum(len(link['fallback']['edges']) + len(link['fallback']['points']) for link in records)
    if size > _MAX_GROUP_GEOMETRY:
        raise ValueError(f'Break at most {_MAX_GROUP_GEOMETRY} saved curves and points at once.')
    return _freeze_projection_records(graph, sketch_id, params, records)


def detach_sketch_links(graph, sketch_id, identifiers):
    """Use the same exact transaction for links selected in the viewport."""
    identifiers = tuple(identifiers)
    if not identifiers or any(not isinstance(value, str) or not value for value in identifiers):
        raise ValueError('Select at least one linked sketch curve or point.')
    selected = set(identifiers)
    if len(selected) != len(identifiers):
        raise ValueError('Select each linked projection only once.')
    sketch = next((feature for feature in graph.features if feature.id == sketch_id), None)
    if sketch is None or sketch.kind != 'planar_sketch' or sketch_id not in graph.results:
        raise ValueError('Edit a sketch with linked geometry first.')
    params = sketch.parameters
    records = [link for link in params.get('links', ()) if link['id'] in selected]
    if len(records) != len(selected) or any('fallback' not in link for link in records):
        raise ValueError('A selected link has no saved geometry to keep.')
    # Ordinary Break Link also works on Include and Intersect records; their
    # BREP coordinates must not be flattened as if they were lost projections.
    return _freeze_projection_records(graph, sketch_id, params, records)


def _freeze_projection_records(graph, sketch_id, params, records):
    before = graph.results[sketch_id]
    matched = {link['id'] for link in records}
    edges, points = [], []
    params['links'] = [link for link in params['links'] if link['id'] not in matched]
    detached = params.setdefault('detached_links', [])
    for link in records:
        identifier, saved = link['id'], link['fallback']
        geometry = restore_sketch_geometry(saved, before.plane, identifier)
        if link['operation'] == 'project_surface' and not _can_freeze(
                saved, _named_curves(before.linked_edges), surface_projection=True):
            raise ValueError('This surface projection has no supported exact cached model-space curve.')
        edges.extend((name, edge, geometry.spatial) for name, edge in geometry.edges)
        points.extend(geometry.points)
        detached.append({'id': identifier, 'geometry': saved})

    candidate = _checked_candidate(graph, sketch_id, matched, params)
    after = candidate.results[sketch_id]
    _prove_frozen_curves(before, after, before.plane, edges)
    if before.off_plane_edge_names != after.off_plane_edge_names:
        raise ValueError('Breaking this link would change which curves belong to the sketch plane.')
    # The independent BREP decoder preserves point order from each record.
    # Prove the exact number and position, including coincident points, rather
    # than accepting an unrelated existing point with the same coordinates.
    expected = (*before.detached_points, *points)
    if len(expected) != len(after.detached_points) or any(
            (point - restored).length > 1.e-8 for point, restored in zip(expected, after.detached_points)):
        raise ValueError('Could not preserve the last saved projection points.')
    _prove_frozen_profile_geometry(graph, candidate, sketch_id)
    return candidate


def break_lost_projection(graph, sketch_id, identifier):
    return break_lost_projections(graph, sketch_id, (identifier,))
