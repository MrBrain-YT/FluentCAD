"""Native MSketch entities for a solved planar profile, in Fusion centimetres."""

from collections import defaultdict
from math import dist, tau
from struct import pack

import build123d as cad

from UI.model.f3d_records import Design, ref, refs, string, wide
from UI.model.f3d_relations import _MASK, _RELATION, relation_data
from UI.model.f3d_timeline import _Reader, _SKETCH, _timeline


_POINT = 'C2CEDAE7-1716-47C1-B7B1-07B70081D0FB'
_VERTEX = '362B7EC3-0F09-47C8-A3BE-DC066715CDAE'
_CURVE = '9FF71F46-205F-484B-A2B5-A245D0D8FE33'
_LINE = 'DCA267ED-D615-4934-B64F-AD805E8003E2'
_CIRCLE = 'F0130424-8B7E-4092-93C9-1CA807482534'
_ELLIPSE = 'FF23079A-D99C-47AB-940E-2F4E18F022AB'
_AXIS = '58751243-FEA8-41E6-BBC9-37960EB8164B'
_CONTROL = 'F279874A-17AB-43DA-BF8E-80259802D06E'
_NURBS = 'EE518F9E-9CC3-4424-9CAB-2B92426E5312'
_SPLINE = 'D82E012F-6DDD-4AED-BDE1-C0F7F9100B9B'
_POLYGON = '73762C3B-82DC-4632-93B0-B8FE1CC5282F'
_ASSOCIATIONS = ('F81C561A-B091-40F8-A875-BA72FD2FBFE8',
                 '4224E565-F64F-4532-93F4-ABE3AB9CA574',
                 '2243F105-E1CA-40F2-A3D7-24507E61AC5E')


def _attribute(name, value):
    return string(name) + string('IntrinsicMetaTypeuint64') + pack('<Q', value)


def _header(tag, point=False):
    data = bytes(5) + pack('<BI', 1, 2 if point else 3) + _attribute('EntityGenesis', 2)
    if point:
        return data + _attribute('pt_tag', tag)
    return data + _attribute('crv_primary_id', tag) + _attribute('crv_secondary_id', 0)


def _style(construction=False):
    color = (.96, .71, .527, .5, 1.) if construction else (0., 0., 0., 1., 1.)
    return bytes(7) + pack('<IIBB5fB', int(construction), 1, 0, 1, *color, 0)


def _unit(a, b):
    length = dist(a, b)
    if length <= 1e-10:
        raise ValueError('Degenerate sketch direction.')
    return tuple((y - x) / length for x, y in zip(a, b, strict=True))


class Sketch:
    """Allocate vertices once, even when several curves meet at the same end."""

    def __init__(self, doc, owner, tag):
        self.doc = doc
        self.owner = owner
        self.tag = tag
        self.members = []
        self.positions = {}
        self.points = {}
        self.lines = {}
        self.incident = defaultdict(list)
        self.constraints = []

    def node(self, guid, data):
        obj = self.doc.allocate()
        self.doc.rows[obj, False] = guid, data
        return obj

    def geometry(self, guid, data=b''):
        obj = self.node(guid, _header(self.tag, guid == _POINT) + data)
        self.members.append(obj)
        self.tag += 1
        return obj

    def point(self, key, position):
        if key not in self.points:
            point = self.points[key] = self.geometry(_POINT)
            self.positions[point] = position
            vertex = self.node(_VERTEX, b'')
            data = (ref(vertex) + bytes(8) + pack('<3d', *position) + bytes(8)
                    + pack('<B5fBI', 1, 0., 0., 0., 1., 1., 0, 1) + ref(vertex) + ref(self.owner))
            self.doc.set(point, self.doc.get(point) + data)
        return self.points[key]

    def curve(self, guid, payload, *vertices):
        data = (payload + b''.join(map(ref, vertices)) + _style(guid in (_AXIS, _CONTROL))
                + bytes(4) + ref(self.owner))
        obj = self.geometry(guid, data)
        for point in filter(None, vertices):
            self.incident[point].append(obj)
        return obj

    def line(self, a, b, guid=_LINE, parent=None):
        p, q = self.positions[a], self.positions[b]
        delta = tuple(y-x for x, y in zip(p, q, strict=True))
        data = pack('<12d', *p, *delta, *_unit(p, q), 0., 0., -1. if parent else 1.)
        if parent:
            data = ref(parent) + data
        return self.curve(guid, data, b, a)

    def circle(self, center, radius, ends=(None, None), direction=(1., 0., 0.), angle=tau):
        data = pack('<12d', *self.positions[center], 0., 0., 1., *direction, radius, 0., angle)
        self.curve(_CIRCLE, data, center, *reversed(ends))

    def arc(self, a, b, through):
        p, q = self.positions[a], self.positions[b]
        edge = cad.Edge.make_three_point_arc(p, through, q)
        center = tuple(edge.arc_center)
        if (cad.Vector(p) - edge.arc_center).cross(edge.tangent_at(0)).Z < 0:
            a, b = b, a
        self.circle(self.point(object(), center), edge.radius, (a, b),
                    _unit(center, self.positions[a]), edge.length / edge.radius)

    def constrain(self, mask, operands, guid=_RELATION):
        self.doc.add_class(_RELATION, '98542EB9-A4F2-4137-A808-DBB5B3CD6159', 3, 'MSketch')
        if guid == _POLYGON:
            self.doc.add_class(guid, _RELATION, 0, 'MSketch')
        obj = self.node(guid, relation_data(self.owner, mask, operands))
        self.constraints.append(obj)

    def ellipse(self, center, tips):
        self.doc.add_class(_ELLIPSE, _CURVE, 2, 'Geometry')
        self.doc.add_class(_AXIS, _LINE, 0, 'Geometry')
        c = self.positions[center]
        axes = [_unit(c, p) for p in tips]
        radii = [dist(c, p) for p in tips]
        obj = self.geometry(_ELLIPSE, pack('<13d', *c, *axes[0], *axes[1], *radii, 0., tau))
        self.incident[center].append(obj)
        lines = []
        for tip in tips:
            other = tuple(2*x-y for x, y in zip(c, tip, strict=True))
            a, b = self.point(object(), other), self.point(object(), tip)
            lines.append(self.line(a, b, _AXIS, obj))
            for point in (a, b):
                self.constrain(1, (point, obj))
        data = ref(center) + b''.join(map(ref, lines)) + b'\0\0' + _style() + bytes(4) + ref(self.owner)
        self.doc.set(obj, self.doc.get(obj) + data)

    def bezier(self, vertices):
        """One clamped polynomial cubic with a linked editable control polygon."""
        self.doc.add_class(_CONTROL, _LINE, 0, 'Geometry')
        self.doc.add_class(_NURBS, _CURVE, 4, 'Geometry')
        self.doc.add_class(_SPLINE, _NURBS, 3, 'MSketch')
        handles = [self.line(a, b, _CONTROL) for a, b in zip(vertices, vertices[1:])]
        obj = self.geometry(_SPLINE, pack('<q', -1))
        a, b = vertices[0], vertices[-1]
        for point in (a, b):
            self.incident[point].append(obj)
        links = []
        for i, guid in enumerate(_ASSOCIATIONS):
            self.doc.add_class(guid, '63D6AD42-466A-40B7-9CCD-EB21BC500EF6', int(i == 0), 'Geometry')
            links.append(self.node(guid, bytes(11) + ref(obj)))
        data = bytes(4) + ref(links[-1]) + bytes(12) + pack('<IB', 3, 1)
        data += ref(links[0]) + ref(b) + ref(a) + b'\1\0'
        data += pack('<IdIII8d', 3, 1e-9, 8, 8, 8, 0., 0., 0., 0., 1., 1., 1., 1.)
        data += pack('<III4dIII', 4, 4, 8, 1., 1., 1., 1., 4, 4, 8)
        data += b''.join(pack('<3d', *self.positions[v]) for v in vertices)
        data += pack('<dBBdd', 1e-12, 1, 1, 0., 1.) + ref(links[1]) + _style() + refs(links) + ref(self.owner)
        self.doc.rows[obj, True] = _NURBS, data
        self.constrain(1 << 31, (*handles, obj), _POLYGON)

    def populate(self, step, transform, constraints):
        def xyz(key):
            return transform(*(d[0] for d in step['points'][key]))

        def at(key):
            return self.point(key, xyz(key))

        for curve in step['curves']:
            kind = curve['type']
            keys = curve.get('points', ())
            if kind == 'line':
                self.lines[frozenset(keys)] = self.line(*map(at, keys))
            elif kind in ('circle', 'arc'):
                self.doc.add_class(_CIRCLE, _CURVE, 0, 'Geometry')
                if kind == 'circle':
                    self.circle(at(curve['center']), curve['radius'][0]/10)
                else:
                    self.arc(at(keys[0]), at(keys[1]), xyz(keys[2]))
            elif kind == 'spline':
                self.bezier(list(map(at, keys)))
            elif kind == 'ellipse':
                self.ellipse(at(curve['center']), list(map(xyz, curve['axes'])))
            else:
                raise ValueError(f'Unsupported planar curve {kind}.')
        for point in self.positions:
            self.doc.set(point + 1, bytes(6) + refs(self.incident[point]) + b'\0' + ref(point))
        for item in constraints:
            kind = item['kind']
            if kind == 'coincident':
                # sketch_curves already merges coincident curve endpoints.
                continue
            if kind not in _MASK or item.get('driven'):
                raise ValueError(f'Unsupported sketch constraint {kind}.')
            self.constrain(_MASK[kind], tuple(self.lines[frozenset(pair)] for pair in item['entities']))


def _placement(doc, entity, frame):
    """Set the datum, the two selected-plane identities and both sketch transforms."""
    axis = frame['axis']
    basis = [(1., 0., 0.), (0., 1., 0.), (0., 0., 1.)]
    normal = basis[axis]
    u, v = basis[(axis+1) % 3], basis[(axis+2) % 3]
    height = frame['origin'][axis] / 10
    origin = tuple(c*height for c in normal)
    row = doc.get(entity)
    doc.set(entity, row[:83] + pack('<9d', *origin, *u, *v) + row[155:])
    for (obj, extra), (guid, data) in list(doc.rows.items()):
        if extra:
            continue
        if guid.startswith('90055C') and data[6:] == pack('<Q', 42):
            doc.set(obj, data[:6] + pack('<Q', 44-axis))
        elif guid.startswith('CC54EC'):
            selected = _Reader(data, 80).ref()
            identity = _Reader(doc.get(selected), 6).ref()
            is_sketch = doc.get(identity)[6:] == pack('<Q', entity)
            point = origin if is_sketch else (0., 0., 0.)
            doc.set(obj, data[:7] + pack('<9d', *point, *u, *v) + data[79:])
        elif guid.startswith('7A6A3D'):
            expr = _Reader(data, 31)
            if expr.text(wide=True) != '0.00 mm':
                raise ValueError('Unexpected default datum dimension.')
            doc.set(obj, data[:31] + wide(f'{height*10:.14g} mm') + data[expr.pos:-20]
                    + pack('<d', height) + data[-12:])
        elif guid.startswith('D91D42'):
            doc.set(obj, data[:25] + pack('<d', height) + data[33:])
        elif guid.startswith(('7B6C3C', 'F47A46')):
            plane = len(data) == 207
            start = 6 if guid.startswith('F47A46') else 48
            if data[start] != 1:
                raise ValueError('Expected an unplaced sketch.')
            axes = (u, v, normal) if plane else (frame['u'], frame['v'], frame['normal'])
            rows = zip(*axes, origin, strict=True)
            pose = b''.join(pack('<4d', *row) for row in rows) + pack('<4d', 0., 0., 0., 1.)
            doc.set(obj, data[:start] + b'\0' + pose + data[start+1:])


def write_sketch(meta, bulk, frame, step, constraints, names):
    """Populate an empty sketch container and its two-way entity references."""
    doc = Design(meta, bulk)
    plane, _ = _timeline(doc.rows, doc.roots)
    entity = _Reader(doc.get(plane[0]), 12).ref()
    _placement(doc, entity, frame)
    support = doc.get(entity)
    label = _Reader(support, 171)
    label.text(wide=True)
    label.take(33)
    start = label.pos
    label.text(wide=True)
    doc.set(entity, support[:start] + wide(names[0]) + support[label.pos:])
    owner, = [obj for (obj, extra), (guid, _) in doc.rows.items() if not extra and guid == _SKETCH]
    data = doc.get(owner, True)
    reader = _Reader(data, 32)
    reader.text(wide=True)
    reader.uint(1)
    start = reader.pos
    origin, = reader.refs()
    root = reader.ref()
    reader.end()
    tree = doc.get(root)
    if tree[10:28] != string('crv_tag_id_idx') or doc.get(owner)[76:84] != bytes([255])*8:
        raise ValueError('Expected an empty native sketch.')
    sketch = Sketch(doc, owner, _Reader(tree, 55).uint(8))

    dx, dy = (sum(x*y for x, y in zip(frame['origin'], direction, strict=True))
              for direction in (frame['u'], frame['v']))

    def transform(u, v):
        return (u+dx)/10, (v+dy)/10, 0.

    sketch.populate(step, transform, constraints)
    doc.set(root, tree[:55] + pack('<Q', sketch.tag) + tree[63:])
    doc.set(owner, data[:32] + wide(names[1]) + data[start-1:start] + refs([origin] + sketch.members) + ref(root), True)
    settings = doc.get(owner)
    doc.set(owner, settings[:85] + refs(sketch.constraints) + settings[89:])
    return doc.serialize()
