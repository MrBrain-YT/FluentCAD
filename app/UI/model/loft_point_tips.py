"""Sharp endpoints and exact circular Point Tangent domes on solid Loft."""
import math

import build123d as cad


def loft_tip_refs(value):
    if (not isinstance(value, dict) or set(value) - {'start', 'end'}):
        raise ValueError('Choose valid Loft point ends.')
    for side, entry in value.items():
        if not isinstance(entry, dict):
            raise ValueError('Choose a named sketch or construction point.')
        kind = entry.get('kind')
        mode = entry.get('mode')
        required = {'kind', 'feature_id', 'mode'}
        if kind == 'sketch_point':
            required.add('name')
        elif kind != 'datum_point':
            raise ValueError('Choose a named sketch or construction point.')
        if mode == 'point_tangent':
            required.add('weight')
        elif mode != 'sharp':
            raise ValueError('Choose Sharp or Point Tangent for each Loft point.')
        if (set(entry) != required or not isinstance(entry.get('feature_id'), str)
                or not entry['feature_id'] or kind == 'sketch_point'
                and (not isinstance(entry.get('name'), str) or not entry['name'])):
            raise ValueError('The Loft point reference is malformed.')
        yield side, entry


def loft_tip_dependencies(value):
    return {entry['feature_id'] for _, entry in loft_tip_refs(value)}


def loft_tip_position(entry, results):
    from UI.model.parametric_sketch import ParametricSketch

    source = results.get(entry['feature_id'])
    if entry['kind'] == 'datum_point':
        if not isinstance(source, cad.Vector):
            raise ValueError('The construction point for Loft is missing.')
        point = source
    else:
        if not isinstance(source, ParametricSketch):
            raise ValueError('The sketch point for Loft is missing.')
        state = source.constraint_status
        if state is None or entry['name'] not in state.points:
            raise ValueError('The named sketch point for Loft is missing.')
        point = source.plane.from_local_coords((*state.points[entry['name']], 0.))
    if not all(math.isfinite(value) for value in point):
        raise ValueError('Loft point coordinates must be finite.')
    return point


def resolve_loft_tips(value, results, number):
    resolved = {}
    for side, entry in loft_tip_refs(value):
        point = loft_tip_position(entry, results)
        weight = number(entry['weight']) if entry['mode'] == 'point_tangent' else None
        if weight is not None and not .1 <= weight <= 5.:
            raise ValueError('Point Tangent weight must be between 0.1 and 5.')
        resolved[side] = entry['mode'], point, weight
    return resolved


def _distance_to_plane(face, point):
    center = face.center()
    return abs((point - center).dot(face.normal_at()))


def _point_tangent_dome(profile, point, weight):
    # A true cubic meridian with an axial tangent at the circular rim and
    # radial tangent at the pole. Revolving this native curve produces a
    # smooth terminal point, not a pointed cone with a display annotation.
    from UI.model.closed_ring_loft import _circle_wire

    if profile.inner_wires():
        raise ValueError('Point Tangent currently needs one circular rim without holes.')
    center, radius = _circle_wire(profile.outer_wire())
    vector = point - center
    height = vector.length
    if height <= max(1., radius) * 1.e-7:
        raise ValueError('Place the Point Tangent tip away from the section plane.')
    normal = vector.normalized()
    if abs(normal.dot(profile.normal_at())) < 1. - 1.e-8:
        raise ValueError('Point Tangent currently needs a tip on the circular section axis.')
    radial = (profile.outer_wire().edges()[0].position_at(0) - center).normalized()
    rim = center + radial * radius
    influence = weight / (1. + weight)
    curve = cad.Edge.make_bezier(rim, rim + normal * (influence * height),
                                 point + radial * (influence * radius), point)
    section = cad.Face(cad.Wire([curve, cad.Edge.make_line(point, center), cad.Edge.make_line(center, rim)]))
    return cad.Solid.revolve(section, 360., cad.Axis(center, normal))


def build_loft_with_point_tips(profiles, tips, *, clean=True):
    if not profiles:
        raise ValueError('A point Loft needs at least one closed section.')
    if any(profile.inner_wires() for profile in profiles):
        raise ValueError('Point Loft cannot end a hollow section at one vertex.')
    for side, (mode, point, _weight) in tips.items():
        face = profiles[0 if side == 'start' else -1]
        radius = face.bounding_box().diagonal
        if _distance_to_plane(face, point) <= max(1., radius) * 1.e-7:
            raise ValueError('The terminal Loft point must be off the adjacent section plane.')
    if any(row[0] == 'point_tangent' for row in tips.values()):
        if len(profiles) != 1 or len(tips) != 1:
            raise ValueError('Point Tangent currently supports one circular section and one axial point.')
        _, point, weight = next(iter(tips.values()))
        return _point_tangent_dome(profiles[0], point, weight)
    if len(profiles) == 1 and len(tips) == 2:
        face = profiles[0]
        distances = [(row[1] - face.center()).dot(face.normal_at()) for row in tips.values()]
        if distances[0] * distances[1] >= 0:
            raise ValueError('Place two sharp ends on opposite sides of the single Loft section.')
    vertices = {side: cad.Vertex(*row[1]) for side, row in tips.items()}
    loft_sections = [*([vertices['start']] if 'start' in vertices else []), *profiles,
                     *([vertices['end']] if 'end' in vertices else [])]
    return cad.loft(loft_sections, clean=clean)
