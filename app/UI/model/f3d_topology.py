"""Assign Fusion persistent face names using the evaluated OCCT operation graph."""

from dataclasses import dataclass
from math import dist

import build123d as cad
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp
from OCP.TopTools import TopTools_IndexedMapOfShape
from OCP.TopoDS import TopoDS

from UI.model.f3d_asm import _integer, _ref, _number
from UI.model.f3d_kernel import records
from UI.model.f3d_profiles import _placement
from UI.model.f3d_profiles_regions import _pieces
from UI.model.f3d_timeline import _Reader
from UI.model.geometry_references import resolve_reference
from UI.model.profiles import native_sketch_edges


@dataclass(frozen=True)
class Tag:
    owner: int | tuple[int, ...]
    token: int
    sketch: bytes = b''


def _faces(solid):
    index = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(solid.wrapped, TopAbs_FACE, index)
    return [cad.Face(TopoDS.Face_s(index.FindKey(i))) for i in range(1, index.Extent()+1)]


def _samples(face):
    # Keep samples on the actual trim. UV box centres can lie inside a hole.
    return [edge.position_at(t) for edge in face.edges() for t in (0., .3, .7)]


def _inherit(face, previous):
    if face in previous:
        return previous[face]
    sample = _samples(face)
    candidates = {tag for old, tag in previous.items() if old.geom_type == face.geom_type
                  and all(old.distance_to(pt) <= 2.e-6 for pt in sample)}
    if not candidates and face.geom_type == cad.GeomType.PLANE:
        # A join can extend an existing plane beyond its former trim.
        candidates = {tag for old, tag in previous.items() if old.geom_type == face.geom_type
                      and old.normal_at().dot(face.normal_at()) > 1.-1.e-9
                      and all(face.distance_to(pt) <= 2.e-6 for pt in _samples(old))}
    if len(candidates) == 1:
        return candidates.pop()
    return None


def retained_faces(solid, previous):
    """Rebind names to a copied seed whose OCCT entities were recreated."""
    from collections import Counter

    updated = {face: _inherit(face, previous) for face in _faces(solid)}
    if Counter(updated.values()) != Counter(previous.values()):
        raise ValueError('Pattern changed the topology of its original body.')
    return updated


def _sides(doc, graph, sketch, profile, frame, owner):
    solved = graph.results[sketch['id']]
    matrix = _Reader(doc.get(profile.owner, True), 4).ref()
    axes, _ = _placement(doc, matrix, frame)
    if hasattr(solved, 'profiles'):
        edges = native_sketch_edges(solved.tools, tuple(solved.plane.z_dir))
    else:
        def point(key):
            xy = sketch['points'][key]
            return (cad.Vector(frame['origin']) + cad.Vector(frame['u'])*xy[0][0]
                    + cad.Vector(frame['v'])*xy[1][0])
        edges = [cad.Edge.make_line(*(point(k) for k in c['points'])) for c in sketch['curves']]
    pieces = list(_pieces(edges, sketch['curves'], profile.curve_tags, axes))
    holes = {u for group in profile.groups for ring in group.loops[1:] for u in ring}
    for key, use in enumerate(profile.sides, 3):
        part = [cad.Edge(edge.Edge()) for edge, u in pieces if (use.tag, use.part) == (u.tag, u.part)]
        sense = 4294967295 if use in holes else int(not use.reverse)
        sketch_tag = f'{use.tag} 0 {sense} 0 {use.part} {use.count}'.encode('ascii')
        if not part:
            raise ValueError('Missing source curve segment in extrusion.')
        yield Tag(owner, key, sketch_tag), part


def _extruded(face, origin, normal, depth, sides, owner):
    points = _samples(face)
    heights = [(p-origin).dot(normal) for p in points]
    for i, h in enumerate((0., depth), 1):
        if all(abs(z-h) <= 2.e-6 for z in heights):
            return Tag(owner, i)
    projected = [p-normal*z for p, z in zip(points, heights, strict=True)]
    choices = [tag for tag, parts in sides if all(any(edge.distance_to(p) < 3.e-6 for edge in parts)
                                                  for p in projected)]
    if len(choices) != 1:
        raise ValueError('Cannot identify the generating sketch curve of an extrusion wall.')
    return choices[0]


def extruded_faces(doc, graph, plan, step, profile, owner, solid, previous):
    steps = {s['id']: s for s in plan['steps']}
    sketch = steps[step['source']]
    frame = steps[sketch['source']]['frame']
    origin, normal = cad.Vector(frame['origin']), cad.Vector(frame['normal'])
    sides = list(_sides(doc, graph, sketch, profile, frame, owner))
    return {f: _inherit(f, previous) or _extruded(f, origin, normal, step['distance'][0], sides, owner)
            for f in _faces(solid)}


def _reference(graph, step, reference, entities):
    src = step['source']
    i = resolve_reference(reference, graph.results[src], src, body_names=graph.body_names.get(src))
    return entities[i]


def support_face(graph, step, previous):
    spec = graph.feature_step(step['id']).parameters
    face = _reference(graph, step, spec['face'], graph.results[step['source']].faces())
    tag = previous[face]
    if face.geom_type != cad.GeomType.PLANE or list(previous.values()).count(tag) != 1:
        raise ValueError('The selected face has no unique planar support name.')
    return tag


def fillet_edges(graph, step, previous):
    spec = graph.feature_step(step['id']).parameters
    edges = graph.results[step['source']].edges()
    selected, operands = [], []
    refs = step['references'] if 'references' in step else spec['edges']
    for item, ref in zip(step['edges'], refs, strict=True):
        edge = _reference(graph, step, ref, edges)
        a, b = [face for face in previous if edge in face.edges()]
        others = []
        if 'circle' in item:
            if a.geom_type == cad.GeomType.PLANE:
                a, b = b, a
        else:
            start, end = map(cad.Vector, item['vertices'])
            middle = edge.position_at(.5)
            if edge.geom_type == cad.GeomType.CIRCLE:
                axis = (middle-start).cross(end-start).normalized()
                item.update(arc_center=list(edge.arc_center), radius=edge.radius, normal=list(axis))
            elif edge.geom_type != cad.GeomType.LINE and 'spline' not in item:
                raise ValueError('Unsupported native fillet curve.')
            if a.normal_at(middle).cross(b.normal_at(middle)).dot(end-start) < 0:
                a, b = b, a
            for point in (end, start):
                cap, = [f for f in previous if f != a and f != b and
                        any(dist(tuple(v), tuple(point)) < 1.e-6 for v in f.vertices())]
                others.append(cap)
        selected.append(edge)
        operands.append([(previous[f].owner, previous[f].token) for f in (a, b, *others)])
    return selected, operands


def rounded_faces(solid, owner, edges, previous):
    result = {}
    seen = set()
    for face in _faces(solid):
        tag = _inherit(face, previous)
        if tag is None:
            # Tangent neighbours share a boundary and hence the same minimum
            # distance. Use a witness inside this blend rather than on the seam.
            witness = face.position_at(.5, .5)
            distances = sorted((edge.distance_to(witness), i) for i, edge in enumerate(edges, 1))
            if len(distances) > 1 and abs(distances[0][0]-distances[1][0]) < 1.e-7:
                raise ValueError('Ambiguous fillet face at an edge transition.')
            token = distances[0][1]
            tag = Tag(owner, token)
            seen.add(token)
        result[face] = tag
    if len(seen) != len(edges):
        raise ValueError('Missing fillet result faces.')
    return result


def _attribute(rows, obj, data):
    if _number(rows[obj][1][0]) != -1:
        raise ValueError('Duplicate persistent attribute.')
    rows[obj][1][0] = _ref(len(rows))
    rows.append(('ATTRIB_CUSTOM-attrib', [_ref(-1), _integer(-1), _ref(-1), _ref(-1), _ref(obj), *data]))


def _generic(rows, obj, token, owner=None, ordinal=0):
    text = str(token).encode('ascii')
    data = [(7, b'generic_tag_attrib_def'), _integer(3), _integer(3), _integer(-1),
            (7, b'generic_tag_attrib_def '), _integer(1), _integer(len(text)), (7, text), _integer(ordinal)]
    path = () if owner is None else owner if isinstance(owner, tuple) else (owner,)
    data.extend([_integer(len(path)), *map(_integer, path)])
    _attribute(rows, obj, [*data, _integer(0)])


def tagged_solid(solid, faces, body_tag, body_key):
    """Emit the named faces and paired sketch attributes at extrusion starts."""
    rows = records([solid])
    rows[1][1][1] = _integer(0)
    _generic(rows, 1, body_tag, ordinal=body_key)
    face_ids = [i for i, (kind, _) in enumerate(rows) if kind == 'face']
    tags = dict(zip(face_ids, (faces[f] for f in _faces(solid)), strict=True))
    for obj, tag in tags.items():
        _generic(rows, obj, tag.token, tag.owner)
    for i, (kind, fields) in enumerate(rows):
        if kind != 'coedge':
            continue
        partner = _number(fields[5])
        if partner <= i:
            continue
        def side(j):
            loop = _number(rows[j][1][8])
            return tags[_number(rows[loop][1][5])]
        a, b = side(i), side(partner)
        if b.token == 1 and not b.sketch:
            a, b = b, a
        if a.token == 1 and a.owner == b.owner and b.sketch:
            for obj in (i, partner):
                _attribute(rows, obj, [(7, b'sketch_attrib_def'), _integer(1), _integer(1),
                                       _integer(3), (7, b.sketch)])
    return rows
