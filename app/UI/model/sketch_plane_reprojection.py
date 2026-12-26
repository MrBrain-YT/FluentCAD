"""Conservative review of non-isometric but still linked sketch projections."""
from dataclasses import dataclass
import json
import math

import build123d as cad

from UI.model.sketch_line_snap import PROJECTED_ORIGIN_COINCIDENT
from UI.model.sketch_projection_curves import sketch_curve_name


_SUPPORTED_LINKS = frozenset({'edge', 'vertex', 'sketch_curve', 'component_origin'})
_CONICS = frozenset({cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE})
_CURVE_TYPES = _CONICS | {cad.GeomType.LINE, cad.GeomType.BEZIER, cad.GeomType.BSPLINE}
_TOPOLOGY = 'Reprojecting would change the sketch profile topology or boundary identity.'
_LINKS = 'Reprojecting would lose a projected edge, point, or endpoint identity.'
_TOL = 2.e-7


@dataclass(frozen=True)
class ReprojectedSketch:
    link_ids: tuple
    profile_keys: frozenset


@dataclass(frozen=True)
class ReprojectedExtrusion:
    name: str
    old_volume: float
    new_volume: float
    bodies: tuple = ()
    draft_angles: tuple = ()


@dataclass(frozen=True)
class ReprojectedPrism:
    position: int
    old_volume: float
    new_volume: float
    span: tuple
    openings: int = 0


def can_reproject_live_links(parameters, *, fixed_spatial_ids=None):
    links = parameters.get('links', ())
    if fixed_spatial_ids is None:
        # The panel may offer this review based on record types; applying
        # it still requires the separate exact model-space curve certification.
        from UI.model.sketch_redefine_plane import _stationary_reprojection_names

        fixed_spatial_ids = {link['id'] for link in links if _stationary_reprojection_names(link)}
    eligible = [link for link in links if link['id'] not in fixed_spatial_ids]
    return (bool(eligible) and all(link.get('operation') == 'project'
                                  and link.get('kind') in _SUPPORTED_LINKS for link in eligible))


def _cached_names(link):
    saved = link.get('fallback')
    if not isinstance(saved, dict) or saved.get('space', 'sketch') != 'sketch':
        raise ValueError(_LINKS)
    curves = tuple(row[0] for row in saved['edges'])
    anchors = tuple(row[0] for row in saved.get('endpoint_anchors', ()))
    if len(set(curves)) != len(curves) or len(set(anchors)) != len(anchors):
        raise ValueError(_LINKS)
    return curves, len(saved['points']), anchors


def _live_directed_conic_witness(link, sketch, name, edge):
    from UI.model.sketch_projected_endpoints import oriented_edge_endpoints, restore_endpoint_anchors

    from UI.model.sketch_brep_blend_endpoints import validate_brep_blend_ends

    if edge.is_closed:
        return False
    try:
        if link.get('kind') == 'edge':
            # Only the existing ordered and non-survivor-tracking body-local
            # vertex recipe can authorize an exact model-edge family change.
            validate_brep_blend_ends(link)
        elif link.get('kind') == 'sketch_curve' and 'curve_reference' not in link:
            recipe = json.loads(link['curve'])
            if not (isinstance(recipe, list) and len(recipe) == 3 and recipe[0] == 'arc'
                    and type(recipe[2]) is int and recipe[2] == 0):
                return False
        else:
            return False
        if name not in sketch.live_blend_projections:
            return False
        live_edge, authored = sketch.blend_projected_edges[name]
        if live_edge is not edge:
            return False
        saved = restore_endpoint_anchors(link['fallback'].get('endpoint_anchors'), sketch.plane,
                                         ((name, edge),), False)
        if len(saved) != 1 or saved[0][0] != name:
            return False
        stored = saved[0][1]
        # Verify the same ordered ends in the independently rebuilt live
        # geometry and the new archive recipe, not just an unordered pair.
        direct = oriented_edge_endpoints(edge, authored)
        restored = oriented_edge_endpoints(edge, stored)
        return (all(map(math.isfinite, direct)) and direct == restored and direct[0] != direct[1]
                and all(math.dist(a, b) <= _TOL for a, b in zip(authored, stored, strict=True)))
    except (KeyError, TypeError, ValueError):
        return False


def prepared_exact_conic_transition_parameters(params, original):
    """Temporarily re-evaluate eligible conics only on an explicit redefine candidate.

    Normal source edits still enforce the saved circle/ellipse kind. The
    candidate is never applied unless review_live_reprojection independently
    confirms surviving names, projected planar cycles and downstream profiles.
    """
    from UI.model.sketch_exact_orthographic import EXACT_ORTHOGRAPHIC_CONIC

    links = params.get('links', ())
    if len({link['id'] for link in links}) != len(links):
        return params, False
    live = dict(original.linked_edges)
    prepared = []
    needs_review = False
    for link in links:
        clean = link
        if (link.get('operation') == 'project' and link.get('kind') in ('sketch_curve', 'edge')
                and link.get(EXACT_ORTHOGRAPHIC_CONIC) is True):
            names, points, endpoints = _cached_names(link)
            if (len(names) == 1 and not points
                    and (edge := live.get(names[0])) is not None
                    and edge.geom_type in _CONICS and _planar_result(edge, original.plane)
                    and ((edge.is_closed and not endpoints)
                         or (endpoints == names and _live_directed_conic_witness(link, original, names[0], edge)))):
                clean = {key: value for key, value in link.items() if key != 'fallback'}
                needs_review = True
        prepared.append(clean)
    return ({**params, 'links': prepared}, True) if needs_review else (params, False)


def _planar_result(edge, plane):
    bounds = plane.to_local_coords(edge).bounding_box()
    return (edge.is_valid and edge.geom_type in _CURVE_TYPES and edge.length > _TOL
            and max(abs(bounds.min.Z), abs(bounds.max.Z)) <= _TOL)


def _compatible_images(before, after):
    return (before.is_closed == after.is_closed
            and (before.geom_type == after.geom_type or {before.geom_type, after.geom_type} <= _CONICS))


def _linked_review(old, new, old_links, new_links, transform, same_curves, *, fixed_spatial_ids):
    from UI.model.sketch_exact_orthographic import EXACT_ORTHOGRAPHIC_CONIC

    if (len(old_links) != len(new_links) or len(old.linked_points) != len(new.linked_points)
            or len(old.linked_edges) != len(new.linked_edges)):
        raise ValueError(_LINKS)
    before, after = dict(old.linked_edges), dict(new.linked_edges)
    if (len(before) != len(old.linked_edges) or len(after) != len(new.linked_edges)
            or before.keys() != after.keys()):
        raise ValueError(_LINKS)
    changed_links, changed_curves = [], set()
    for previous, candidate in zip(old_links, new_links, strict=True):
        if ({key: value for key, value in previous.items() if key != 'fallback'}
                != {key: value for key, value in candidate.items() if key != 'fallback'}):
            raise ValueError(_LINKS)
        if previous['id'] in fixed_spatial_ids:
            saved = previous['fallback']
            from UI.model.sketch_redefine_plane import _stationary_reprojection_names

            names = _stationary_reprojection_names(previous)
            if (previous != candidate or not names or saved.get('space') != 'model' or saved.get('points')
                    or not names <= before.keys() or not names <= after.keys()):
                raise ValueError(_LINKS)
            continue
        names, count, anchors = _cached_names(previous)
        if (names, count, anchors) != _cached_names(candidate):
            raise ValueError(_LINKS)
        changed = False
        for name in names:
            if (name not in before or not _compatible_images(before[name], after[name])
                    or not _planar_result(after[name], new.plane)):
                raise ValueError(_LINKS)
            if (previous.get(EXACT_ORTHOGRAPHIC_CONIC) is True and not before[name].is_closed
                    and before[name].geom_type != after[name].geom_type
                    and (names != (name,) or anchors != names or count
                         or not _live_directed_conic_witness(previous, old, name, before[name])
                         or not _live_directed_conic_witness(candidate, new, name, after[name]))):
                raise ValueError('The exact projected arc no longer retains its two directed source ends.')
            if not same_curves(((name, before[name]),), ((name, after[name]),), transform):
                changed_curves.add(name)
                changed = True
        old_points = previous['fallback']['points']
        new_points = candidate['fallback']['points']
        for original, moved in zip(old_points, new_points, strict=True):
            if (len(original) != 2 or len(moved) != 2 or not all(math.isfinite(value) for value in moved)):
                raise ValueError(_LINKS)
            if math.dist(original, moved) > _TOL:
                changed = True
        if changed:
            changed_links.append(previous['id'])
    return tuple(changed_links), frozenset(changed_curves)


def _mentions_point(value, point):
    if isinstance(value, str):
        return value == point
    if isinstance(value, (tuple, list, dict)):
        return any(_mentions_point(item, point) for item in
                   (value.values() if isinstance(value, dict) else value))
    return False


def review_projected_origin_guides(old, new, params):
    """Certify changes confined to independent construction line endpoints."""
    before, after = old.constraint_status, new.constraint_status
    if before is None or after is None or before.points.keys() != after.points.keys():
        return frozenset(), frozenset()
    changed = {name for name, pos in before.points.items() if math.dist(pos, after.points[name]) > 1.e-9}
    if not changed:
        return frozenset(), frozenset()
    failure = 'Only independent construction lines may move with reprojected component origins.'
    if any(params.get(group) for group in ('offsets', 'corners', 'mirrors', 'patterns')):
        raise ValueError(failure)
    source = dict(old.origin_snap_points)
    target = dict(new.origin_snap_points)
    old_curves, new_curves = dict(old.projectable_curves), dict(new.projectable_curves)
    constraints = params.get('constraints', ())
    entities = params['entities']
    guides = set()
    for endpoint in sorted(changed):
        mentions = [entry for entry in constraints if _mentions_point(entry['entities'], endpoint)]
        if (len(mentions) != 1 or mentions[0]['kind'] != PROJECTED_ORIGIN_COINCIDENT
                or mentions[0]['entities'][0] != endpoint):
            raise ValueError(failure)
        identifier = mentions[0]['entities'][1]
        if identifier not in source or identifier not in target:
            raise ValueError('A construction endpoint cannot reproject from an unresolved component origin.')
        indices = [index for index, entity in enumerate(entities) if _mentions_point(entity, endpoint)]
        if len(indices) != 1:
            raise ValueError(failure)
        entity = entities[indices[0]]
        endpoints = entity.get('points', ())
        if (entity.get('type') != 'line' or entity.get('construction') is not True
                or len(endpoints) != 2 or endpoint not in endpoints or any(name not in before.points for name in endpoints)
                or set(entity) != {'type', 'points', 'construction'}):
            raise ValueError(failure)
        guide = sketch_curve_name(entity, 0)
        for sketch, state, world, curves in ((old, before, source[identifier], old_curves),
                                             (new, after, target[identifier], new_curves)):
            projected = tuple(sketch.plane.to_local_coords(cad.Vector(world)))
            edge = curves.get(guide)
            if (abs(projected[2]) > _TOL or math.dist(projected[:2], state.points[endpoint]) > _TOL
                    or edge is None or edge.geom_type != cad.GeomType.LINE or not _planar_result(edge, sketch.plane)):
                raise ValueError(failure)
            for station, name in enumerate(endpoints):
                local = tuple(sketch.plane.to_local_coords(edge.position_at(station)))
                if math.dist(local, (*state.points[name], 0.)) > _TOL:
                    raise ValueError(failure)
        guides.add(guide)
    return frozenset(changed), frozenset(guides)


def _boundary_tokens(profile_key):
    payload = json.loads(profile_key)
    return [json.loads(token) for token in payload[0]]


def _wire_signature(face):
    wires = face.inner_wires()
    return len(face.outer_wire().edges()), tuple(sorted(len(wire.edges()) for wire in wires))


def _validate_profile_set(old, new, changed_curves, transform, same_moved_geometry):
    keys = old.profile_keys
    if (len(old.profiles) != len(new.profiles) or not all(isinstance(key, str) for key in (*keys, *new.profile_keys))
            or len(set(keys)) != len(keys) or len(set(new.profile_keys)) != len(new.profile_keys)
            or set(keys) != set(new.profile_keys)):
        raise ValueError(_TOPOLOGY)
    target = dict(zip(new.profile_keys, new.profiles, strict=True))
    resized = set()
    for key, face in zip(keys, old.profiles, strict=True):
        changed = target[key]
        if not _same_profile_topology(face, changed):
            raise ValueError(_TOPOLOGY)
        exact_move = same_moved_geometry(face, changed, transform, 'area')
        if exact_move:
            continue
        if not any(len(token) == 2 and token[0] == 'linked' and token[1] in changed_curves
                   for token in _boundary_tokens(key)):
            raise ValueError(_TOPOLOGY)
        resized.add(key)
    return frozenset(resized)


def _same_profile_topology(before, after):
    return (after.is_valid and math.isfinite(after.area) and after.area > _TOL**2
            and _wire_signature(before) == _wire_signature(after))


def review_live_reprojection(original, changed, old_step, new_step, transform, same_curves, same_moved_geometry,
                             *, fixed_spatial_ids=frozenset()):
    if not can_reproject_live_links(old_step.parameters,fixed_spatial_ids=fixed_spatial_ids):
        raise ValueError('Reprojecting here requires stable planar edge, vertex, curve, or component origin links.')
    links, names = _linked_review(original, changed, old_step.parameters['links'], new_step.parameters['links'],
                                  transform, same_curves,fixed_spatial_ids=fixed_spatial_ids)
    profiles = _validate_profile_set(original, changed, names, transform, same_moved_geometry)
    return ReprojectedSketch(links, profiles)


def _span(body, plane):
    bounds = plane.to_local_coords(body).bounding_box()
    return bounds.min.Z, bounds.max.Z


def _matching_prisms(bodies, profiles, plane, overlap):
    """Match complete prisms, not profile area, bounding box, or list order."""
    assigned = {}
    local = [(_span(body, plane), body.center()) for body in bodies]
    for key, profile in profiles:
        candidates = []
        for i, body in enumerate(bodies):
            interval, center = local[i]
            lo, hi = interval
            extent = hi-lo
            if (not all(map(math.isfinite, (lo, hi, body.volume))) or extent <= _TOL
                    or not math.isclose(body.volume, profile.area*extent, rel_tol=1.e-7, abs_tol=_TOL)
                    or (profile.center()+plane.z_dir*((lo+hi)*.5)-center).length > _TOL):
                continue
            reference = cad.Solid.extrude(profile.translate(plane.z_dir*lo), plane.z_dir*extent)
            if (reference.is_valid and
                    math.isclose(overlap(reference, body, 'volume'), body.volume, rel_tol=1.e-8, abs_tol=_TOL)):
                candidates.append(i)
        if len(candidates) != 1 or candidates[0] in assigned:
            raise ValueError('The selected profiles no longer map to separate exact extrusion bodies.')
        index = candidates[0]
        assigned[index] = (key, local[index][0])
    if len(assigned) != len(bodies):
        raise ValueError('The selected profiles no longer map to separate exact extrusion bodies.')
    return assigned


def _matching_drafts(bodies, profiles, plane, recipe, overlap):
    from UI.model.reprojected_polygon_draft import drafted_reference

    assigned = {}
    def body_geometry(body):
        axial = [plane.to_local_coords(vertex.center()).Z for vertex in body.vertices()]
        if not axial or not all(math.isfinite(z) for z in axial):
            raise ValueError('The reviewed draft has no finite cap endpoints.')
        # The planar cap vertices give the signed endpoints, including
        # native circular seams, without tessellation or BRep
        # bounding boxes inflated by the stored edge tolerances.
        span = min(axial), max(axial)
        counts = len(axial), len(body.edges()), len(body.faces())
        return span, counts, body.center()

    local = [body_geometry(body) for body in bodies]
    for key, profile in profiles:
        expected = drafted_reference(profile, plane, recipe)
        volume = expected.volume
        reference_span, reference_counts, center = body_geometry(expected)
        if any(abs(a - b) > _TOL for a, b in zip(recipe.span, reference_span, strict=True)):
            raise ValueError('The reviewed draft did not retain the exact extrusion extent.')
        candidates = [i for i, body in enumerate(bodies)
                      if local[i][1] == reference_counts
                      and all(abs(a - b) <= _TOL for a, b in zip(local[i][0], reference_span, strict=True))
                      and (local[i][2] - center).length <= _TOL
                      and math.isclose(body.volume, volume, rel_tol=1.e-8, abs_tol=_TOL)
                      and math.isclose(overlap(expected, body, 'volume'), volume, rel_tol=1.e-8, abs_tol=_TOL)]
        if len(candidates) != 1 or candidates[0] in assigned:
            raise ValueError('The selected profiles no longer map to separate exact extrusion bodies.')
        index = candidates[0]
        assigned[index] = (key, local[index][0])
    if len(assigned) != len(bodies):
        raise ValueError('The selected profiles no longer map to separate exact extrusion bodies.')
    return assigned


def review_resized_extrusion(step, old, new, pairs, old_plane, new_plane, overlap, *, variables=None):
    """Certify each old and regenerated isolated tool and its stable body slot."""
    from UI.model.reprojected_polygon_draft import PolygonDraft

    if step.parameters.get('tangent_chain'):
        raise ValueError(f'“{step.name}” must be a straight fixed-distance extrusion to accept a changed projection.')
    draft = PolygonDraft.from_feature(step, variables)
    if (not 1 <= len(pairs) <= 12 or len(old) != len(pairs) or len(new) != len(pairs)
            or len({key for key, _, _ in pairs}) != len(pairs)
            or any(not body.is_valid for body in (*old, *new))):
        raise ValueError('A changed projection needs one separate valid solid per selected profile (up to 12).')
    previous = [(key, face) for key, face, _ in pairs]
    projected = [(key, face) for key, _, face in pairs]
    opening_counts = {key: len(before.inner_wires()) for key, before, _ in pairs}
    if any(opening_counts[key] != len(face.inner_wires()) for key, face in projected):
        raise ValueError('Reprojecting would change the number of openings in one extrusion profile.')
    if draft is None:
        before = _matching_prisms(old, previous, old_plane, overlap)
        after = _matching_prisms(new, projected, new_plane, overlap)
    else:
        before = _matching_drafts(old, previous, old_plane, draft, overlap)
        after = _matching_drafts(new, projected, new_plane, draft, overlap)
    rows = []
    for i, previous in enumerate(old):
        old_key, span = before[i]
        new_key, last = after[i]
        if old_key != new_key:
            raise ValueError('A reprojected profile would move to a different extrusion body identity.')
        if any(abs(a-b) > _TOL for a,b in zip(span,last,strict=True)):
            raise ValueError(f'“{step.name}” did not retain the exact extrusion extent of the resized profile.')
        rows.append(ReprojectedPrism(i+1, previous.volume, new[i].volume, last, opening_counts[old_key]))
    return ReprojectedExtrusion(step.name, sum(body.volume for body in old),
                                sum(body.volume for body in new), tuple(rows), () if draft is None else draft.angles)
