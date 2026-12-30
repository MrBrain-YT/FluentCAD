"""Replace a B79 sketch's geometry and its native Extrude region selection.

The caller supplies one unconstrained placeholder per sketch. Its placement,
name, origin, graph nodes, persistent selection identity and depth stay intact.
No reference document is used to construct the records.
"""

from copy import copy
from dataclasses import dataclass
from itertools import accumulate
from struct import pack, unpack_from

import build123d as cad

from UI.model.f3d_desktop import _PROFILE, _SELECTION
from UI.model.f3d_profiles_regions import Group, Use, selected_groups
from UI.model.f3d_records import ref, refs, string
from UI.model.f3d_relations import _MASK
from UI.model.f3d_sketch import Sketch, _CIRCLE, _ELLIPSE, _LINE, _POINT, _SPLINE, _VERTEX
from UI.model.f3d_timeline import _Reader, _SKETCH, _data, _timeline
from UI.model.parametric_sketch import circle_radius_name


_TRACKED = 'B7F34D7B-DAC4-41A5-B67D-D672537C3BFA'
_SIDE = '335CC7BD-BBE5-40AA-9E8C-5EC99D427A3A'
_CARRIER = '2DEE34BE-FA70-4D54-979C-164D86FDA786'
_BODY = 'ABA79BE7-D8D2-4C17-B59B-C2035E111F77'
_RELATIONS = {
    **_MASK, 'collinear': 2, 'equal_length': 8, 'parallel': 16,
    'coincident_origin': 1, 'point_on_line': 1, 'point_on_arc': 1, 'point_on_circle': 1,
    'concentric': 4, 'concentric_arc_circle': 4, 'concentric_arc_arc': 4,
    'symmetric': 1024, 'symmetric_line': 1024, 'symmetric_circle': 1024,
    'equal_radius': 2048, 'equal_radius_arc_circle': 2048, 'equal_radius_arc_arc': 2048,
    'midpoint': 4096,
}


@dataclass(frozen=True)
class Profile:
    """Sketch tags in plan order and side uses in tracking-key order (from 3)."""

    owner: int
    extrusion: int
    curve_tags: tuple[int, ...]
    groups: tuple[Group, ...]
    sides: tuple[Use, ...]
    body_key: int


class _ProfileSketch(Sketch):
    def __init__(self, doc, owner, tag, step):
        super().__init__(doc, owner, tag)
        self.tags = []
        self.curves = []
        self.joints = {name for curve in step['curves'] for name in curve.get('points', ())}

    def geometry(self, guid, data=b''):
        obj = super().geometry(guid, data)
        if guid in (_LINE, _CIRCLE, _ELLIPSE, _SPLINE):
            self.tags.append(self.tag - 1)
            self.curves.append(obj)
        return obj

    def ellipse(self, center, tips):
        # A conic owns its centre. Tie it to a coincident contour point by a
        # relation, regardless of which curve was drawn first.
        if any(self.points.get(name) == center for name in self.joints):
            point = center
            center = self.point(object(), self.positions[point])
            self.constrain(1, (center, point))
        # The desktop ellipse stores the clockwise minor direction. Keep the
        # major tip (and hence the parameter seam) at its authored position.
        c = cad.Vector(self.positions[center])
        a, b = map(cad.Vector, tips)
        if (a-c).cross(b-c).Z > 0:
            tips[1] = tuple(2*c-b)
        super().ellipse(center, tips)

    def _operands(self, spec, step):
        # Follow the same endpoint aliases as sketch_curves, including a
        # manually closed polyline with two names at the same vertex.
        operands = dict(self.points)
        curves = iter(zip(step['curves'], self.curves, strict=True))
        for i, item in enumerate(spec['entities']):
            kind = item['type']
            if kind in ('circle', 'ellipse'):
                curve, obj = next(curves)
                raw = item['center']
                if isinstance(raw, str):
                    operands[raw] = self.points[curve['center']]
                    if kind == 'circle':
                        operands[raw, circle_radius_name(i)] = obj
                continue
            points = item['points']
            runs = zip(points, points[1:]) if kind == 'line' else [tuple(points)]
            for keys in runs:
                curve, obj = next(curves)
                for raw, solved in zip(keys, curve['points'], strict=True):
                    if isinstance(raw, str) and solved in self.points:
                        operands[raw] = self.points[solved]
                if all(isinstance(k, str) for k in keys):
                    operands[keys] = obj
                    operands[keys[1], keys[0], *keys[2:]] = obj
        return operands

    def relations(self, spec, step, axes, frame, origin, transform):
        if not spec.get('constraints'):
            return
        operands = self._operands(spec, step)
        for item in spec['constraints']:
            kind = item['kind']
            if item.get('driven') or kind not in _RELATIONS:
                raise ValueError(f'Unsupported native profile constraint {kind}.')
            if kind == 'coincident':
                continue  # The plan already joins the curve endpoints.
            if kind in ('horizontal', 'vertical'):
                axis = cad.Vector(frame['u' if kind == 'horizontal' else 'v'])
                if max(abs(axis.dot(d)) for d in axes[:2]) < 1.-1.e-10:
                    raise ValueError('Rotated sketch axes cannot preserve a horizontal or vertical constraint.')
                kind = 'horizontal' if abs(axis.dot(axes[0])) > .5 else 'vertical'
            try:
                members = [operands[k if isinstance(k, str) else tuple(k)] for k in item['entities']]
            except KeyError as exc:
                raise ValueError(f'Missing sketch entity for native constraint {kind}.') from exc
            if kind == 'coincident_origin':
                if cad.Vector(transform(0., 0.)).length > 1.e-9:
                    raise ValueError('Sketch origin differs from the native origin.')
                members.append(origin)
            self.constrain(_RELATIONS[kind], members)


def _placement(doc, matrix, frame):
    data = doc.get(matrix)
    if data[6] == 1:
        axes = tuple(map(cad.Vector, ((1, 0, 0), (0, 1, 0), (0, 0, 1))))
        origin = cad.Vector(0, 0, 0)
    else:
        pose = unpack_from('<16d', data, 7)
        axes = tuple(cad.Vector(pose[i:12:4]) for i in range(3))
        origin = cad.Vector(pose[3:12:4]) * 10
    offset = cad.Vector(frame['origin']) - origin
    u, v = cad.Vector(frame['u']), cad.Vector(frame['v'])
    if abs(cad.Vector(frame['normal']).dot(axes[2])) < 1.-1.e-9:
        raise ValueError('Sketch and placeholder planes are not parallel.')

    def transform(x, y):
        p = offset + u*x + v*y
        return p.dot(axes[0])/10., p.dot(axes[1])/10., 0.

    return axes, transform


def _replace_geometry(doc, owner, step, spec, frame):
    primary = _data(doc.rows, owner, _SKETCH)
    settings = _Reader(primary, 62)
    settings.text(wide=True)
    settings.take(9)
    start = settings.pos
    if settings.refs() or settings.uint(1) != 1 or settings.refs():
        raise ValueError('Expected an unconstrained placeholder sketch.')
    data = doc.get(owner, True)
    fields = _Reader(data, 4)
    matrix = fields.ref()
    fields.take(6)
    root = fields.ref()
    fields.text(wide=True)
    fields.take(1)
    members = fields.pos
    origin, *discard = fields.refs()
    if fields.ref() != root:
        raise ValueError('Mismatched sketch geometry root.')
    fields.end()
    _data(doc.rows, origin, _POINT)
    for obj in discard:
        kind, payload = doc.rows[obj, False]
        if kind not in (_LINE, _POINT) or not payload.endswith(ref(owner)):
            raise ValueError('Expected only placeholder points and lines.')
        if kind == _POINT:
            vertex = _Reader(payload, len(payload)-22).ref()
            if not _data(doc.rows, vertex, _VERTEX).endswith(ref(obj)):
                raise ValueError('Invalid placeholder point companion.')
            del doc.rows[vertex, False]
        del doc.rows[obj, False]

    tree = doc.get(root)
    if tree[10:28] != string('crv_tag_id_idx'):
        raise ValueError('Missing shared sketch tag counter.')
    sketch = _ProfileSketch(doc, owner, _Reader(tree, 55).uint(8), step)
    axes, transform = _placement(doc, matrix, frame)
    sketch.populate(step, transform, ())
    sketch.relations(spec, step, axes, frame, origin, transform)
    doc.set(root, tree[:55] + pack('<Q', sketch.tag) + tree[63:])
    doc.set(owner, data[:members] + refs([origin, *sketch.members]) + ref(root), True)
    doc.set(owner, primary[:start] + refs(sketch.constraints) + primary[start+4:])
    return tuple(sketch.tags), axes


def _entry(use, sense):
    return pack('<IQQIIIQ', 3, use.tag, 0, sense, use.part, use.count, 0)


def _regions(groups):
    def loops(rings):
        data = bytearray(pack('<I', len(rings)))
        for i, ring in enumerate(rings):
            data.extend(pack('<I', len(ring)))
            for use in ring:
                data.extend(_entry(use, use.reverse))
            data.append(int(i == 0))
        return data

    data = bytearray(pack('<I', len(groups)))
    for group in groups:
        data.extend(loops(group.loops))
        data.extend(pack('<I', len(group.atomic)))
        for cell in group.atomic:
            data.extend(loops(cell))
    return bytes(data)


def _side_records(groups):
    for group in groups:
        for hole, ring in enumerate(group.loops):
            for i, use in enumerate(ring):
                neighbours = pack('<II', 0, 0)
                if len(ring) > 1:
                    a, b = ring[i-1].tag, ring[(i+1) % len(ring)].tag
                    if use.reverse != bool(hole):
                        a, b = b, a
                    neighbours = pack('<IQIQ', 1, a, 1, b)
                yield use, (bytes(6) + pack('<III', 1, 0, 1)
                            + _entry(use, 0xffffffff if hole else 1) + neighbours)


def _tracking(doc, extrusion, groups):
    """Replace the side carriers and result body's sorted token/offset table."""
    data = doc.get(extrusion)
    tracked = _Reader(data, len(data)-59).ref()
    r = _Reader(_data(doc.rows, tracked, _TRACKED), 6)
    *sides, (body, _) = [(r.ref(), r.uint(8)) for _ in range(r.uint())]
    r.uint(8)
    r.end()
    for side, _ in sides:
        carrier = _Reader(_data(doc.rows, side, _SIDE), 10).ref()
        _data(doc.rows, carrier, _CARRIER)
        del doc.rows[side, False], doc.rows[carrier, False]

    uses, links = [], []
    for key, (use, payload) in enumerate(_side_records(groups), 3):
        side, carrier = doc.allocate(), doc.allocate()
        doc.rows[side, False] = _SIDE, bytes(5) + b'\1' + bytes(4) + ref(carrier) + b'\0'
        doc.rows[carrier, False] = _CARRIER, payload
        uses.append(use)
        links.append(ref(side) + pack('<Q', key))
    body_key = 3 + len(links)
    links.append(ref(body) + pack('<Q', body_key))
    doc.set(tracked, bytes(6) + pack('<I', len(links)) + b''.join(links) + pack('<Q', body_key+1))

    data = _data(doc.rows, body, _BODY)
    r = _Reader(data, 7)
    r.text(wide=True)
    r.take(8)
    start = r.pos
    r.text()
    r.take(4*r.uint())
    tokens = sorted(map(str, range(3, body_key)))
    offsets = list(accumulate(map(len, tokens), initial=0))
    table = string(''.join(tokens)) + pack(f'<I{len(offsets)}I', len(offsets), *offsets)
    doc.set(body, data[:start] + table + data[r.pos:])
    return tuple(uses), body_key


def _binding(doc, index, dimensioned=False):
    timeline = _timeline(doc.rows, doc.roots)
    sketches = [obj for obj, kind, _ in timeline if kind == 'planar_sketch']
    if index >= len(sketches):
        raise ValueError('Missing placeholder sketch.')
    scope = sketches[index]
    reader = _Reader(doc.get(scope), 7)
    if (reader.refs() and not dimensioned) or reader.take(5) != pack('<IB', 1, 0):
        raise ValueError('Unexpected dimensioned sketch scope.')
    owner = reader.ref()
    selected = []
    for extrusion, kind, children in timeline:
        if kind != 'extrude':
            continue
        for member in children:
            guid, data = doc.rows[member, False]
            if guid != _SELECTION:
                continue
            operand = _Reader(data, 6)
            profile = operand.ref()
            operand.take(4)
            operand.text(wide=True)  # Persistent asset GUID.
            if operand.text(wide=True) != str(owner):
                continue
            if not _data(doc.rows, profile, _PROFILE).startswith(bytes(6) + ref(member)):
                raise ValueError('Invalid profile selection backlink.')
            selected.append((extrusion, profile))
    return owner, selected


def _existing_geometry(doc, owner, frame):
    """Retain the solved sketch's dimensions and references to its original curves."""
    marker = b'crv_primary_id' + pack('<I', 23) + b'IntrinsicMetaTypeuint64'
    tags = []
    for guid, data in doc.rows.values():
        if guid in (_LINE, _CIRCLE) and data.endswith(ref(owner)):
            tags.append(unpack_from('<Q', data, data.index(marker)+len(marker))[0])
    axes, _ = _placement(doc, _Reader(doc.get(owner, True), 4).ref(), frame)
    return tuple(sorted(tags)), axes


def replace_profile(doc, graph, plan, index, *, dimensioned=False, skip=()):
    """Write the sketch once and bind each extrusion to its own selected regions.

    Index counts planar_sketch steps only, starting at zero. Run on the
    labeled B79 Design before participant/body edits. Each returned Profile
    exposes the generated curve and side identities for downstream tagging.
    A rejected replacement leaves the caller's document unchanged.
    """
    steps = plan['steps']
    sketches = [s for s in steps if s['kind'] == 'planar_sketch']
    if not 0 <= index < len(sketches):
        raise ValueError('Unknown sketch ordinal.')
    step = sketches[index]
    frame, = [s['frame'] for s in steps if s['id'] == step['source']]
    extrudes = [s for s in steps if s['kind'] in ('extrude', 'revolve') and s['source'] == step['id']]
    specs = {f.id: f.parameters for f in graph.features}
    work = copy(doc)
    work.rows = doc.rows.copy()
    work.classes = doc.classes.copy()
    owner, bindings = _binding(work, index, dimensioned)
    bindings = [(k, path) for k, path in bindings if k not in skip]
    if dimensioned:
        tags, axes = _existing_geometry(work, owner, frame)
        if len(tags) != len(step['curves']):
            raise ValueError('Changed native dimensions or missing profile curves.')
    else:
        tags, axes = _replace_geometry(work, owner, step, specs[step['id']], frame)
    result = {}
    for operation, (extrusion, profile) in zip(extrudes, bindings, strict=True):
        groups = selected_groups(graph.results[step['id']], step, specs[operation['id']], tags, axes,
                                 regions=operation.get('regions'))
        work.set(profile, work.get(profile)[:17] + _regions(groups))
        sides, body_key = _tracking(work, extrusion, groups)
        result[operation['id']] = Profile(owner, extrusion, tags, groups, sides, body_key)
    doc.rows, doc.classes, doc.next_id = work.rows, work.classes, work.next_id
    return result
