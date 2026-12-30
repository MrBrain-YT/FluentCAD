"""Persistent face names and oriented geometric witnesses of a fillet edge set."""

from collections import defaultdict
from math import cos, dist, hypot, isclose, isfinite, sin, tau
from struct import pack
from typing import NamedTuple

from UI.model.f3d_records import string


class FaceTag(NamedTuple):
    """Name from generic_tag_attrib_def. design_id belongs to the creating feature."""

    design_id: int
    token: str | int
    selector: int = 1


LINE = '50AEE8B4-9456-4DD7-847D-6F6C909BBB9D'
CIRCLE = 'B0B3FA59-C374-444F-B424-24AA5DE41645'
SPLINE = '2319971D-8E07-441A-8F16-11C8F6F862D4'


def _point(xyz):
    if len(xyz) != 3 or not all(map(isfinite, xyz)):
        raise ValueError('Invalid fillet edge coordinates.')
    return tuple(value / 10 for value in xyz)


def _spline_witness(edge):
    """EntityTracking v2 has separate arrays for knots, weights and XYZ poles."""
    spec = edge['spline']
    start, end = map(_point, edge['vertices'])
    degree, knots, weights = spec['degree'], spec['knots'], spec['weights']
    poles = [_point(p) for p in spec['poles']]
    if (type(degree) is not int or not 1 <= degree < len(poles)
            or len(knots) != len(poles) + degree + 1
            or not all(map(isfinite, knots)) or sorted(knots) != list(knots)
            or not knots[0] == knots[degree] < knots[-degree-1] == knots[-1]
            or len(weights) not in (0, len(poles)) or not all(isfinite(w) and w > 0 for w in weights)
            or dist(poles[0], start) > 1.e-7 or dist(poles[-1], end) > 1.e-7):
        raise ValueError('Invalid native fillet spline witness.')

    def array(values):
        return pack(f'<III{len(values)}d', len(values), len(values), 8, *values)

    # Each array stores its size, capacity and growth increment. The final
    # two bounds are active and refer to the actual clamped knot interval.
    return (bytes(2) + pack('<Id', degree, 1.e-9) + array(knots) + array(weights)
            + pack('<III', len(poles), len(poles), 8) + b''.join(pack('<3d', *p) for p in poles)
            + pack('<dBBdd', 1.e-12, 1, 1, knots[0], knots[-1]))


def witness(edge):
    """Return a line, circle, arc or NURBS in Fusion's database units (cm)."""
    if 'spline' in edge:
        kind = SPLINE
        data = _spline_witness(edge)
    elif 'circle' in edge:
        center = _point(edge['circle'])
        axis = edge['normal']
        radius = edge['radius']
        if (len(axis) != 3 or not isclose(hypot(*axis), 1.) or not isfinite(radius)
                or radius <= 0 or not isclose(edge['length'], tau * radius, rel_tol=1.e-8)):
            raise ValueError('Invalid circular fillet edge.')
        # Project the most perpendicular coordinate axis onto the circle plane.
        index = min(range(3), key=lambda i: abs(axis[i]))
        vector = [(i == index) - axis[index] * axis[i] for i in range(3)]
        scale = hypot(*vector)
        direction = [v / scale for v in vector]
        kind = CIRCLE
        data = pack('<12d', *center, *axis, *direction, radius / 10, 0., tau)
    elif 'arc_center' in edge:
        center = _point(edge['arc_center'])
        start, end = map(_point, edge['vertices'])
        radius = edge['radius'] / 10
        axis = edge['normal']
        if not isfinite(radius) or radius <= 0 or len(axis) != 3:
            raise ValueError('Invalid circular arc for fillet.')
        sweep = edge['length'] / edge['radius']
        if (not 0 < sweep < tau or not isclose(hypot(*axis), 1.) or
                not all(isclose(dist(v, center), radius, abs_tol=1.e-8) for v in (start, end))):
            raise ValueError('Invalid circular arc for fillet.')
        direction = [(v-c)/radius for v, c in zip(start, center, strict=True)]
        x, y, z = axis
        u, v, w = direction
        tangent = (y*w - z*v, z*u - x*w, x*v - y*u)
        last = [c + radius * (cos(sweep)*u + sin(sweep)*v)
                for c, u, v in zip(center, direction, tangent, strict=True)]
        if not isclose(hypot(*tangent), 1.) or dist(last, end) > 1.e-7:
            raise ValueError('Fillet arc direction and endpoints disagree.')
        kind = CIRCLE
        data = pack('<12d', *center, *axis, *direction, radius, 0., sweep)
    else:
        start, end = map(_point, edge['vertices'])
        if start == end or not isclose(10 * dist(start, end), edge['length'], rel_tol=1.e-9):
            raise ValueError('Expected a straight fillet edge or a complete circle.')
        kind = LINE
        data = pack('<6d', *start, *(b-a for a, b in zip(start, end)))
    return kind, bytes(6) + data + bytes(3) + b'\x01\x00'


def _face(tag, identities):
    token = str(tag.token)
    if (token not in identities.get(tag.design_id, ()) or not 0 < tag.design_id < 2**31
            or not 0 < tag.selector < 2**32):
        raise ValueError('Invalid persistent fillet face tag.')
    # One name per operand, one Design reference per name, no discriminator.
    return pack('<I', tag.selector) + string(token) + pack('<IIiI', 0, 1, tag.design_id, 0)


def _fan(*ordinals):
    # Each face is an ordinal in the prefix and an optional closing-table index.
    return [len(ordinals), *(word for i in ordinals for word in (i, -1)), 0, 0, -1]


def recipe(edge, tags, identities):
    """Name the incident faces, followed by the other face at each line endpoint."""
    tags = tuple(FaceTag(*tag) for tag in tags)
    if len(tags) != (2 if 'circle' in edge else 4) or tags[0] == tags[1]:
        raise ValueError('Missing or ambiguous fillet edge face tags.')
    prefix = bytes(6) + pack('<III', 1, 3, len(tags))
    prefix += b''.join(_face(tag, identities) for tag in tags) + bytes(4)
    # Opposite three-face fans identify the ends of an open edge. A complete
    # circle has no distinguished ends. Its parameter seam may move on edit.
    clauses = [] if 'circle' in edge else [_fan(0, 1, 2), _fan(3, 1, 0)]
    program = [-1, -1, 2, 0, -1, 1, -1, len(clauses), -1]
    for clause in clauses:
        program.extend(clause)
    return prefix + string('edge_recipe_data') + pack(f'<{len(program)}i', *program)


def _xyz(point):
    return tuple(point[axis] for axis in 'xyz')


def _same_spline(spec, curve):
    """Compare the complete, clamped NURBS carrier of the input edge."""
    if curve['kind'] != 'nurbs' or curve['degree'] != spec['degree'] or curve['periodic']:
        return False
    poles = curve['poles']['points']
    if len(poles) != len(spec['poles']) or len(spec['knots']) != len(curve['knots']):
        return False
    if not all(isclose(a, b, abs_tol=1.e-10) for a, b in zip(spec['knots'], curve['knots'], strict=True)):
        return False
    if curve['poles']['kind'] == 'rational':
        if not spec['weights'] or not all(isclose(p['weight'], w) for p, w in
                                           zip(poles, spec['weights'], strict=True)):
            return False
        poles = [p['point'] for p in poles]
    elif spec['weights']:
        return False
    return all(dist(_xyz(p), q) <= 1.e-7 for p, q in zip(poles, spec['poles'], strict=True))


def edge_tags_from_cadir(step, cadir):
    """Resolve plan edges against a cadmpeg readback of the *input* solid.

    Match circle axes up to sign and avoid the seam point. An open edge needs
    two distinct endpoints and a unique third face at each one.
    """
    geometry = cadir['geometry']
    if cadir['units']['length'] != 'millimeter' or len(geometry['bodies']) != 1:
        raise ValueError('Expected one millimetre solid for fillet selection.')
    names = defaultdict(list)
    for tag in cadir['native']['f3d']['persistent_subentity_tags']:
        if tag['target']['kind'] == 'face':
            identity, = tag['design_references']
            names[tag['target']['value']].append(FaceTag(identity, tag['token'], tag['selector']))
    points = {p['id']: _xyz(p['position']) for p in geometry['points']}
    vertices = {v['id']: points[v['point']] for v in geometry['vertices']}
    curves = {c['id']: c['geometry']['value'] for c in geometry['curves']
              if c['geometry']['kind'] == 'solved'}
    loops = {loop['id']: loop['face'] for loop in geometry['loops']}
    sides, incident = defaultdict(list), defaultdict(set)
    for use in geometry['coedges']:
        sides[use['edge']].append((use['sense'], loops[use['owner_loop']]))
    for item in geometry['edges']:
        for vertex in item['ends'].values():
            incident[vertex].update(face for _, face in sides[item['id']])

    def candidates(edge):
        for item in geometry['edges']:
            curve = curves.get(item.get('carrier', {}).get('curve'))
            if not curve:
                continue
            start, end = item['ends']['start'], item['ends']['end']
            closed = 'circle' in edge
            arc = 'arc_center' in edge
            if closed or arc:
                # The chord can have exactly the same two endpoints. Even
                # two arcs can share both endpoints and their support circle.
                center = edge['circle'] if closed else edge['arc_center']
                if (curve['kind'] != 'circle' or closed != (start == end)
                        or dist(center, _xyz(curve['center'])) > 1.e-7
                        or not isclose(edge['radius'], curve['radius'], abs_tol=1.e-7)):
                    continue
                dot = sum(a*b for a, b in zip(edge['normal'], _xyz(curve['axis']), strict=True))
                if not isclose(abs(dot), 1.):
                    continue
                if closed:
                    yield item['id'], dot < 0, ()
                    continue
                lo, hi = item['carrier']['param_range']
                if not isclose(edge['length'], abs(hi-lo)*curve['radius'], abs_tol=1.e-7):
                    continue
                reversed_arc = (dot < 0) != (hi < lo)
            elif 'spline' in edge:
                if not _same_spline(edge['spline'], curve):
                    continue
            elif curve['kind'] != 'line':
                continue
            a, b = edge['vertices']
            for reverse, first, last in ((False, start, end), (True, end, start)):
                if arc and reverse != reversed_arc:
                    continue
                if dist(a, vertices[first]) <= 1.e-7 and dist(b, vertices[last]) <= 1.e-7:
                    yield item['id'], reverse, (first, last)

    tags = []
    for edge in step['edges']:
        found = list(candidates(edge))
        if len(found) != 1:
            raise ValueError('Missing or ambiguous fillet edge in input state.')
        key, reverse, endpoints = found[0]
        uses = dict(sides[key])
        if len(sides[key]) != 2 or set(uses) != {'forward', 'reversed'}:
            raise ValueError('Expected a two-sided fillet edge.')
        faces = [uses['reversed'], uses['forward']]
        if reverse:
            faces.reverse()
        for vertex in endpoints:
            other, = incident[vertex] - set(uses.values())
            faces.append(other)
        if any(len(names[face]) != 1 for face in faces):
            raise ValueError('Missing or ambiguous ASM face name.')
        tags.append(tuple(names[face][0] for face in faces))
    return tags
