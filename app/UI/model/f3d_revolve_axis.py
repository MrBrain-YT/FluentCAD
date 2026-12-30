"""Revolve axes attached to an origin axis or a persistent sketch line."""

from math import isfinite
from struct import pack, unpack_from

import build123d as cad

from UI.model.f3d_desktop import _IDENTITY, _PATH, _SELECTION, _TRACKING
from UI.model.f3d_edits import _links, _read, _row, _stamp, _version
from UI.model.f3d_records import ref, refs, string
from UI.model.f3d_sketch import Sketch, _CIRCLE, _CURVE as _SKETCH_CURVE, _ELLIPSE, _LINE, _POINT, _style
from UI.model.f3d_timeline import _Reader, _SKETCH, _SUPPORT, _data

_AXIS = '19031004-3AB6-4D13-ABBF-C51EE214688D'
_ORIGIN_PICK = '90055C05-546C-4EE7-B3C9-3DD922AD0C9C'
_POINT_PICK = 'D95DBAC0-238B-4429-A0AD-4AE5BEE79ADF'
_LINE_PICK = 'E2CEFD18-D755-4E09-8E7F-953A2F6D43F8'
_PROGENITOR = 'CB4F4CC2-9D6F-48BA-9B1F-20C1992C9C9C'
_CURVE = '518AD6D6-763A-472C-9F19-9CFF03E8DC45'
_SEGMENT = '50AEE8B4-9456-4DD7-847D-6F6C909BBB9D'
_GROUP = '2CA5A1CD-C99B-4C9B-91AF-57989148E841'
_FLAG = '2DF7DA30-A4E4-4260-AFD1-D9C7154CB44B'
_EPS = 1.e-8


def vectors(origin, direction):
    if (len(origin) != 3 or len(direction) != 3 or not all(map(isfinite, (*origin, *direction)))
            or cad.Vector(direction).length < 1.e-12):
        raise ValueError('Expected a finite nonzero Revolve axis.')
    return cad.Vector(origin), cad.Vector(direction).normalized()


def principal(origin, direction):
    return (origin.cross(direction).length < _EPS
            and max(map(abs, direction)) > 1.-1.e-14
            and sum(abs(v) > _EPS for v in direction) == 1)


def _origin_axis(doc, origin, direction):
    """Get both the reference and the finite display segment from the origin."""
    for (key, extra), (guid, data) in doc.rows.items():
        if extra or guid != _AXIS:
            continue
        x, y, z, u, v, w, low, high = unpack_from('<8d', data, 62)
        p, d = cad.Vector(x, y, z), cad.Vector(u, v, w)
        if d.cross(direction).length < _EPS and (origin-p).cross(d).length < _EPS:
            segment = pack('<6d', *(p+d*low), *(d*(high-low)))
            return _ORIGIN_PICK, bytes(6) + pack('<Q', key), segment, bytes(3) + b'\x01', 0


def _tag(data, name):
    marker = string(name) + string('IntrinsicMetaTypeuint64')
    return unpack_from('<Q', data, data.index(marker)+len(marker))[0]


def _construction(doc, owner, start, end):
    """Represent an explicit in-plane axis by a new editable construction line."""
    doc.add_class(_LINE, _SKETCH_CURVE, 2, 'Geometry')
    data = doc.get(owner, True)
    r = _Reader(data, 21)
    root = r.ref()
    r.text(True)
    r.take(1)
    pos = r.pos
    members = r.refs()
    if r.ref() != root:
        raise ValueError('Invalid native sketch geometry root.')
    r.end()
    tree = doc.get(root)
    if tree[10:28] != string('crv_tag_id_idx'):
        raise ValueError('Missing sketch tag counter.')
    sketch = Sketch(doc, owner, _Reader(tree, 55).uint(8))
    a = sketch.point(0, tuple(start))
    b = sketch.point(1, tuple(end))
    line = sketch.line(a, b)
    value = doc.get(line)
    suffix = _style() + bytes(4) + ref(owner)
    if not value.endswith(suffix):
        raise ValueError('Unexpected sketch line appearance.')
    # A standalone construction line uses the default curve colour. The
    # tinted style of ellipse axes/control polygons has different semantics.
    doc.set(line, value[:-len(suffix)] + suffix[:7] + pack('<I', 1) + suffix[11:])
    for point in (a, b):
        doc.set(point+1, bytes(6) + refs([line]) + b'\0' + ref(point))
    doc.set(root, tree[:55] + pack('<Q', sketch.tag) + tree[63:])
    doc.set(owner, data[:pos] + refs(members+sketch.members) + ref(root), True)
    return doc.get(line)


def _placement(doc, owner):
    matrix = doc.get(_read(doc.get(owner, True), 4))
    pose = matrix[6:7] if matrix[6] else matrix[6:135]
    transform = ((1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1., 0., 0., 0., 0., 1.)
                 if matrix[6] else unpack_from('<16d', matrix, 7))
    return pose, *(cad.Vector(transform[i:12:4]) for i in range(4))


def _reference_point(doc, owner, selection, placement, direction, origin):
    """Resolve the selected outer loop if the caller supplied a manual step."""
    data = doc.get(_read(selection, 6))
    r = _Reader(data, 17)
    if not r.uint() or not r.uint():
        raise ValueError('Missing Revolve profile.')
    tags = {unpack_from('<Q', r.take(40), 4)[0] for _ in range(r.uint())}
    _, u, v, normal, offset = placement
    for (key, extra), (guid, row) in doc.rows.items():
        if extra or guid not in (_LINE, _CIRCLE, _ELLIPSE) or not row.endswith(ref(owner)):
            continue
        if _tag(row, 'crv_primary_id') not in tags:
            continue
        marker = string('crv_secondary_id') + string('IntrinsicMetaTypeuint64')
        x, y, z = unpack_from('<3d', row, row.index(marker)+len(marker)+8)
        p = (offset + u*x + v*y + normal*z)*10
        if abs(direction.cross(p-origin).dot(normal)) > _EPS:
            return p
    raise ValueError('Unable to orient Revolve relative to its selected region.')


def _axial_edges(doc, owner, placement, direction, origin):
    """A boundary segment on the axis generates no swept face."""
    _, u, v, normal, offset = placement
    for (key, extra), (guid, row) in doc.rows.items():
        if extra or guid != _LINE or not row.endswith(ref(owner)):
            continue
        x, y, z, dx, dy, dz = unpack_from('<6d', row, len(row)-171)
        p = offset + u*x + v*y + normal*z
        delta = u*dx + v*dy + normal*dz
        if (p-origin/10).cross(direction).length < _EPS and delta.cross(direction).length < _EPS:
            yield _tag(row, 'crv_primary_id')


def _sketch_axis(doc, owner, origin, direction, step, placement):
    doc.add_class(_POINT_PICK, _TRACKING, 0, 'EntityTracking')
    doc.add_class(_LINE_PICK, _POINT_PICK, 0, 'EntityTracking')
    pose, u, v, normal, offset = placement
    delta = origin/10 - offset
    if abs(normal.dot(delta)) > _EPS or abs(normal.dot(direction)) > _EPS:
        raise ValueError('A Revolve construction axis must lie in the profile plane.')
    p = cad.Vector(delta.dot(u), delta.dot(v), 0.)
    d = cad.Vector(direction.dot(u), direction.dot(v), 0.)
    if step.get('axis_kind') == 'sketch_line':
        lines = []
        q = p + d*(step['axis_length']/10)
        for (key, extra), (guid, row) in doc.rows.items():
            if extra or guid != _LINE or not row.endswith(ref(owner)):
                continue
            x, y, z, dx, dy, dz = unpack_from('<6d', row, len(row)-171)
            start = cad.Vector(x, y, z)
            end = start + cad.Vector(dx, dy, dz)
            if any((start-a).length < _EPS and (end-b).length < _EPS for a, b in ((p, q), (q, p))):
                lines.append(row)
        if len(lines) != 1:
            raise ValueError('Missing or ambiguous native Revolve sketch line.')
        line, = lines
    else:
        line = _construction(doc, owner, p, p+d)

    def endpoint(pos):
        point = _data(doc.rows, _read(line, len(line)-pos), _POINT)
        key = _row(doc, _POINT_PICK, bytes(6) + pack('<QQ', owner, _tag(point, 'pt_tag')))
        return _row(doc, _PROGENITOR, bytes(6) + ref(key) + b'\0')

    last, first = endpoint(75), endpoint(64)
    x, y, z, dx, dy, dz = unpack_from('<6d', line, len(line)-171)
    segment = pack('<6d', *(offset + u*x + v*y + normal*z), *(u*dx + v*dy + normal*dz))
    recipe = bytes(6) + pack('<QQQ', _tag(line, 'crv_secondary_id'), owner, _tag(line, 'crv_primary_id'))
    sketch = _read(doc.get(owner), len(doc.get(owner))-15)
    return _LINE_PICK, recipe, segment, ref(last) + b'\0' + ref(first) + pose, sketch


def add_axis(doc, step, feature, profile):
    """Create one complete native linear operand group and its pick."""
    doc.add_class(_CURVE, '872045B4-F653-4691-9752-ABC7684834BF', 2, 'EntityTracking')
    doc.add_class(_SEGMENT, _CURVE, 0, 'EntityTracking')
    template = _data(doc.rows, profile, _GROUP)
    selection = _data(doc.rows, _read(template, 10), _SELECTION)
    r = _Reader(selection, 21)
    r.text(True)
    owner = int(r.text(True))
    _data(doc.rows, owner, _SKETCH)
    path = _data(doc.rows, _read(selection, len(selection)-82), _IDENTITY)
    if len(path) != 175:
        raise ValueError('Unexpected Revolve component path.')
    origin, direction = vectors(step['axis_origin'], step['axis_direction'])
    placement = _placement(doc, owner)
    # Fusion defines a positive partial sweep towards the sketch normal,
    # independently of the direction in which the user drew the axis.
    center = (cad.Vector(step['profile_center']) if 'profile_center' in step else
              _reference_point(doc, owner, selection, placement, direction, origin))
    side = direction.cross(center-origin).dot(placement[3])
    if abs(side) < _EPS:
        raise ValueError('The Revolve profile has no definite sweep direction.')
    for region in step.get('regions', ()):
        if side * direction.cross(cad.Vector(region['center'])-origin).dot(placement[3]) <= 0.:
            raise ValueError('Revolve regions must lie on the same side of the axis.')
    axial = set(_axial_edges(doc, owner, placement, direction, origin))
    if step.get('axis_kind') == 'sketch_line' or not principal(origin, direction):
        axis = _sketch_axis(doc, owner, origin, direction, step, placement)
    else:
        axis = _origin_axis(doc, origin, direction)
        if not axis:
            raise ValueError('Missing principal Revolve axis.')
    kind, recipe, segment, points, sketch = axis

    # Keep both triples and the recipe consecutive. The desktop reader
    # identifies the first pick at group+3 and its recipe at group+6.
    group = _row(doc, _GROUP, b'')
    revision = _row(doc, _SUPPORT[13], b'')
    group_status = _row(doc, _SUPPORT[27], doc.get(_read(template, 72)))
    member = _row(doc, _PATH, b'')
    stamps = _row(doc, _SUPPORT[13], b'')
    status = _row(doc, _SUPPORT[27], doc.get(group_status))
    primary = _row(doc, kind, recipe)
    duplicate = _row(doc, kind, recipe)
    history = bytes(6)
    if sketch:
        history = bytes(5) + pack('<BI', 1, 2)
        for label, pos in (('EdgeEndVertexProgenitor', 0), ('EdgeStartVertexProgenitor', 12)):
            history += string(label) + string('StrongRefMetaType') + ref(_read(points, pos))
    witness = _row(doc, _PROGENITOR, history + ref(duplicate) + b'\0')
    geometry = _row(doc, _SEGMENT, bytes(6) + segment + points + ref(witness))
    flag = _row(doc, _FLAG, _data(doc.rows, _read(template, 27), _FLAG))
    suffix = pack('<I', 33) + template[46:72]

    def tail(state, stamp):
        return suffix + ref(state) + template[83:86] + ref(stamp) + b'\0' + ref(feature)

    doc.set(group, bytes(6) + refs([member]) + bytes(2) + refs([flag])
            + bytes(4) + tail(group_status, revision))
    doc.rows[group, True] = doc.rows[member, True] = doc.rows[feature, True]
    doc.set(member, bytes(6) + ref(primary) + pack('<I', 1) + path[14:174]
            + refs([geometry]) + bytes(4) + tail(status, stamps))
    stamp = _version(doc, profile)[-8:]
    current = ref(member) + stamp
    sources = []
    links = [(group, member, 1)]
    if sketch:
        stamp_id = _read(doc.get(sketch), len(doc.get(sketch))-13)
        sources.append(doc.get(stamp_id)[-27:-8])
        links.append((member, sketch, 4))
    doc.set(stamps, _stamp(current, [*sources, current]))
    doc.set(revision, _stamp(ref(group) + stamp, [current]))
    _links(doc, links)
    return group, member, side < 0, axial
