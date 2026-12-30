"""Persistent face names and geometric witnesses of a constant-radius edge set."""

from collections import defaultdict
from math import dist, hypot, isclose, isfinite, tau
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


def _point(xyz):
    if len(xyz) != 3 or not all(map(isfinite, xyz)):
        raise ValueError('Invalid fillet edge coordinates.')
    return tuple(value / 10 for value in xyz)


def witness(edge):
    """Return a line, circular arc or full circle in Fusion's database units (cm)."""
    if 'circle' in edge:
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
        sweep = edge['length'] / edge['radius']
        if (not 0 < sweep < tau or not isclose(hypot(*axis), 1.) or
                not all(isclose(dist(v, center), radius, abs_tol=1.e-8) for v in (start, end))):
            raise ValueError('Invalid circular arc for fillet.')
        direction = [(v-c)/radius for v, c in zip(start, center, strict=True)]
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


def edge_tags_from_cadir(step, cadir):
    """Resolve plan edges against a cadmpeg readback of the *input* solid.

    Match circle axes up to sign and avoid the seam point. A line needs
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
            if 'circle' in edge:
                if (curve['kind'] != 'circle' or start != end
                        or dist(edge['circle'], _xyz(curve['center'])) > 1.e-7
                        or not isclose(edge['radius'], curve['radius'], abs_tol=1.e-7)):
                    continue
                dot = sum(a*b for a, b in zip(edge['normal'], _xyz(curve['axis']), strict=True))
                if isclose(abs(dot), 1.):
                    yield item['id'], dot < 0, ()
            elif curve['kind'] == 'line':
                a, b = edge['vertices']
                for reverse, first, last in ((False, start, end), (True, end, start)):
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
