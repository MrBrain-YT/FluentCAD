"""Conservative review of non-isometric but still linked sketch projections."""
from dataclasses import dataclass
import json
import math

import build123d as cad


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


def can_reproject_live_links(parameters):
    links = parameters.get('links', ())
    return bool(links) and all(link.get('operation') == 'project' and link.get('kind') in _SUPPORTED_LINKS
                               for link in links)


def _cached_names(link):
    saved = link.get('fallback')
    if not isinstance(saved, dict) or saved.get('space', 'sketch') != 'sketch':
        raise ValueError(_LINKS)
    curves = tuple(row[0] for row in saved['edges'])
    anchors = tuple(row[0] for row in saved.get('endpoint_anchors', ()))
    if len(set(curves)) != len(curves) or len(set(anchors)) != len(anchors):
        raise ValueError(_LINKS)
    return curves, len(saved['points']), anchors


def _planar_result(edge, plane):
    bounds = plane.to_local_coords(edge).bounding_box()
    return (edge.is_valid and edge.geom_type in _CURVE_TYPES and edge.length > _TOL
            and max(abs(bounds.min.Z), abs(bounds.max.Z)) <= _TOL)


def _compatible_images(before, after):
    return (before.is_closed == after.is_closed
            and (before.geom_type == after.geom_type or {before.geom_type, after.geom_type} <= _CONICS))


def _linked_review(old, new, old_links, new_links, transform, same_curves):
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
        names, count, anchors = _cached_names(previous)
        if (names, count, anchors) != _cached_names(candidate):
            raise ValueError(_LINKS)
        changed = False
        for name in names:
            if (name not in before or not _compatible_images(before[name], after[name])
                    or not _planar_result(after[name], new.plane)):
                raise ValueError(_LINKS)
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


def review_live_reprojection(original, changed, old_step, new_step, transform, same_curves, same_moved_geometry):
    if not can_reproject_live_links(old_step.parameters):
        raise ValueError('Reprojecting here requires stable planar edge, vertex, curve, or component origin links.')
    links, names = _linked_review(original, changed, old_step.parameters['links'], new_step.parameters['links'],
                                  transform, same_curves)
    profiles = _validate_profile_set(original, changed, names, transform, same_moved_geometry)
    return ReprojectedSketch(links, profiles)


def review_resized_extrusion(step, old, new, old_profile, new_profile, old_plane, new_plane):
    """Check that the only changed body still has its original axial extent."""
    args = step.parameters
    if (args.get('profiles') is not None and len(args['profiles']) != 1
            or args.get('second_extent') is not None or args.get('taper', 0.) not in (0., '0')
            or args.get('second_taper', 0.) not in (0., '0')
            or args.get('tangent_chain')):
        raise ValueError(f'“{step.name}” must be a single-profile straight extrusion to accept a changed projection.')
    if len(old) != 1 or len(new) != 1 or not new[0].is_valid:
        raise ValueError(f'“{step.name}” did not rebuild as one valid body.')
    first, last = old_plane.to_local_coords(old[0]).bounding_box(), new_plane.to_local_coords(new[0]).bounding_box()
    extent = first.max.Z - first.min.Z
    if (extent <= _TOL or abs(first.min.Z - last.min.Z) > _TOL or abs(first.max.Z - last.max.Z) > _TOL
            or not math.isclose(old[0].volume, old_profile.area * extent, rel_tol=1.e-7, abs_tol=_TOL)
            or not math.isclose(new[0].volume, new_profile.area * extent, rel_tol=1.e-7, abs_tol=_TOL)):
        raise ValueError(f'“{step.name}” did not retain the exact extrusion extent of the resized profile.')
    return ReprojectedExtrusion(step.name, old[0].volume, new[0].volume)
