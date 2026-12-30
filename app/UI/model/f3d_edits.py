"""Native face supports and participant bodies for sequential desktop extrusions."""

from struct import pack, unpack_from

from UI.model.f3d_records import ref, refs, string, wide
from UI.model.f3d_timeline import _Reader, _GRAPH, _MEMBERS, _MANAGER, _NULL_GUID

_BODY = '9716F783-676D-42E0-93F9-EBF273E7C035'
_FACE = '5662F619-2281-4AD9-93DC-1FCFDA1062E7'
_PATH = '6144EA59-3ACA-4172-9F14-A6531E94D69B'
_RECIPE = '7ACC2A03-0261-4879-A14A-A93D661A5BDC'
_TRACKING = '70F5E801-1E8E-436E-8A09-36487F8A2859'
_IDENTITY = 'C46D3EEB-40E1-43FA-83DC-9CB204335417'
_DEPENDENCIES = 'B13113CC-031E-4F93-8240-C4C10728869F'
_TAGS = '5D89B935-3F04-4CAB-81F5-E7B309E7E13F'
_SOLID = 'D26351F0-5940-4D23-AA20-2C35475A6D9E'


def _check(condition):
    if not condition:
        raise ValueError('Unexpected desktop body selection or support layout.')


def _row(doc, guid, data):
    key = doc.allocate()
    doc.rows[key, False] = guid, data
    return key


def _find(doc, guid):
    key, = [i for (i, _), (kind, _) in doc.rows.items() if kind == guid]
    return key


def _read(data, start):
    return _Reader(data, start).ref()


def _refs(doc, key, start, update, extra=False):
    data = doc.get(key, extra)
    r = _Reader(data, start)
    updated = refs(update(r.refs()))
    doc.set(key, data[:start] + updated + data[r.pos:], extra)
    return start + len(updated)


def _extend(doc, key, before, extra):
    """Update feature ownership, dependency order and reciprocal membership."""
    container = _read(doc.get(key, True), 4)
    for child in extra:
        doc.rows[child, True] = doc.rows[key, True]

    def insert(items):
        pos = items.index(before)
        return items[:pos] + extra + items[pos:]

    _refs(doc, _find(doc, _GRAPH), 18, insert)
    _check(doc.rows[container, True][0] == _MEMBERS)
    _refs(doc, container, 4, insert, True)
    position = doc.get(key).index(_NULL_GUID) + len(_NULL_GUID) + 3
    _refs(doc, key, position, insert)


def feature_tags(doc):
    """Component-local persistent IDs used in ASM generic tags and recipes."""
    r = _Reader(doc.get(_find(doc, _TAGS)), 6)
    tags = {}
    for _ in range(r.uint()):
        key = r.uint(8)
        tags[key] = [r.uint(8) for _ in range(r.uint())]
    return tags


def _links(doc, connections):
    key = _find(doc, _DEPENDENCIES)
    data = doc.get(key)
    r = _Reader(data, 7)
    out = bytearray(data[:7])
    for inverse in (False, True):
        if inverse:
            out.extend(ref(r.ref()))
        groups = {}
        for _ in range(r.uint()):
            owner = r.ref()
            groups[owner] = [(r.ref(), r.uint()) for _ in range(r.uint())]
        for source, target, flags in connections:
            owner, node = (target, source) if inverse else (source, target)
            links = groups.setdefault(owner, [])
            _check(all(other != node for other, _ in links))
            links.append((node, flags))
        out.extend(pack('<I', len(groups)))
        for owner, links in groups.items():
            out.extend(ref(owner) + pack('<I', len(links)))
            for node, flags in links:
                out.extend(ref(node) + pack('<I', flags))
    r.end()
    doc.set(key, bytes(out))


def _version(doc, node):
    """Stamped reference to the current revision of a feature or dependency."""
    data = doc.get(node)
    offset = 13 if doc.rows[node, False][0].startswith(('DD405B', 'A07D5F')) else 23
    stamp = _read(data, len(data)-offset)
    data = doc.get(stamp)
    _check(data[-27:-16] == ref(node))
    return data[-27:-8]


def _stamp(own, sources, body=None):
    identity = bytes(4) if not body else pack('<I', 1) + body + sources[-1][-8:]
    return (bytes(6) + identity + pack('<BBI', 1, 1, len(sources))
            + b''.join(sources) + own + bytes(8))


def _recipe(doc, body_tag, face=None, next_tag=0):
    doc.add_class(_RECIPE, _TRACKING, 3, 'EntityTracking')
    prefix = bytes(6) + pack('<IIII', 1, 3, 1, 1)
    if face is not None:
        text = string(str(face)) + pack('<IIQI', 0, 1, body_tag, 0) + string('face_recipe_data')
    else:
        text = string(str(body_tag)) + pack('<IIII', next_tag, 0, 0, 0) + string('body_recipe_data')
    return _RECIPE, prefix + text + pack('<Ii', 0, -1)


def drive_offset(doc, plane, expression):
    placement = _read(doc.get(plane), 23)
    binding = _read(doc.get(placement), len(doc.get(placement))-114)
    parameter = _read(doc.get(binding), 33)
    value = doc.get(parameter)
    r = _Reader(value, 31)
    r.text(wide=True)
    doc.set(parameter, value[:31] + wide(expression) + value[r.pos:])


def attach_face(doc, plane, creator, owner, face):
    """Replace the principal-plane operand with a tracked planar face."""
    doc.add_class(_FACE, _PATH, 3, 'Fusion')
    tree = doc.get(plane)
    placement = _read(tree, 23)
    operand = _read(doc.get(placement), len(doc.get(placement))-99)
    data = doc.get(operand)
    _check(doc.rows[operand, False][0].startswith('5A1BF548-') and len(data) == 267)
    recipe = _read(data, 6)
    matrix = _read(data, 185)
    path = _read(doc.get(matrix), 80)
    anchor = _read(doc.get(path), 6)
    _check(all(doc.rows[k, False][0].startswith(prefix) for k, prefix in (
        (recipe, '90055C'), (matrix, 'CC54EC'), (path, 'CB4F4C'), (anchor, '90055C'))))
    for k in (recipe, matrix, path, anchor):
        del doc.rows[k, False]
    node = _read(doc.get(creator), 155)
    tag = feature_tags(doc)[owner][0]
    _check(recipe == operand + 3)
    selection = recipe
    doc.rows[recipe, False] = _recipe(doc, tag, face=face)
    serial = max((unpack_from('<Q', v, 6)[0] for kind, v in doc.rows.values() if kind == _IDENTITY), default=0)+1
    identity = _row(doc, _IDENTITY, bytes(6) + pack('<Q', serial) + data[21:173] + pack('<QB', 2, 0))
    doc.rows[operand, False] = (_FACE, bytes(8) + ref(selection) + data[17:185] + ref(identity)
                                + refs([node]) + data[-67:])
    stamp = _read(data, len(data)-23)
    doc.set(stamp, _stamp(doc.get(stamp)[-27:-8], [_version(doc, owner)]))
    _links(doc, [(operand, owner, 4)])
    # The datum now measures the distance from the face, not the global origin.
    binding = _read(doc.get(placement), len(doc.get(placement))-114)
    b = doc.get(binding)
    param = _read(b, 33)
    value = doc.get(param)
    r = _Reader(value, 31)
    r.text(wide=True)
    doc.set(param, value[:31] + wide('0.00 mm') + value[r.pos:-20] + bytes(8) + value[-12:])
    doc.set(binding, b[:25] + bytes(8) + b[33:])


def select_body(doc, feature, creator, previous, mode):
    """Convert a new-body extrusion to a participant operation on an existing body."""
    doc.add_class(_BODY, _PATH, 1, 'Fusion')
    kind = {'join': 1, 'cut': 2, 'intersect': 3}[mode]
    first = doc.get(creator)
    node = _read(first, 155)
    _check(doc.rows[node, False][0] == _SOLID)
    body = doc.get(node)[6:82]
    tag = feature_tags(doc)[creator][0]
    data = doc.get(feature)
    _check(data[13:17] == pack('<I', 4) and data[151:155] == pack('<I', 1))
    unused = _read(data, 155)
    profile = _read(data, 136)
    slot = doc.get(profile)
    # The profile, participant and their path references have distinct revisions.
    def duplicate(pos):
        source = _read(slot, pos)
        return _row(doc, *doc.rows[source, False])

    group = _row(doc, doc.rows[profile, False][0], b'')
    group_revision, group_status = duplicate(86), duplicate(72)
    member = _row(doc, _BODY, b'')
    member_revision, member_status = duplicate(86), duplicate(72)
    operand = next(k for (k, e), (guid, b) in doc.rows.items()
                   if not e and guid.startswith('5A1BF548-') and len(b) == 267)
    component = doc.get(operand)[17:181]
    tracker = doc.get(_read(first, len(first)-59))
    next_tag = unpack_from('<Q', tracker, len(tracker)-8)[0] - 1
    recipe = _row(doc, *_recipe(doc, tag, next_tag=next_tag))
    identity = duplicate(27)
    stamp = _version(doc, profile)[-8:]
    refs_to = [_version(doc, creator)]
    if previous != creator:
        refs_to.append(_version(doc, previous))
    for item, parents, data_head in (
        (member, refs_to, bytes(6) + pack('<IQI', 1, tag, 33) + ref(recipe) + component + refs([]) + refs([node])),
        (group, [ref(member) + stamp], bytes(6) + refs([member]) + bytes(2) + refs([identity]) + bytes(4))):
        revision, status = (member_revision, member_status) if item == member else (group_revision, group_status)
        doc.set(revision, _stamp(ref(item) + stamp, parents, body if item == member else None))
        suffix = pack('<I', 8) + slot[-63:-37] + ref(status) + b'\1\0\0' + ref(revision) + b'\0' + ref(feature)
        doc.set(item, data_head + suffix)
    _check(len(doc.get(group)) == 109 and len(doc.get(member)) == 283)
    doc.set(feature, data[:13] + pack('<I', kind) + data[17:151] + bytes(8) + refs([group]) + data[174:])
    _extend(doc, feature, profile, [group, member])
    changes = [(feature, previous, 1024), (feature, group, 1), (group, member, 1), (member, creator, 1)]
    if previous != creator:
        changes.append((member, previous, 2))
    _links(doc, changes)
    revision = _read(data, len(data)-13)
    old = doc.get(revision)
    _check(len(old) == 100)
    doc.set(revision, _stamp(old[-27:-8], [old[16:35], old[35:54], ref(group) + stamp, old[54:73]]))
    return unused


def _bounds(doc, body, shape):
    """Update both component and body caches, stored as maximum then minimum."""
    box = shape.bounding_box()
    coords = pack('<6d', *(v/10 for v in (*box.max, *box.min)))
    props = _read(doc.get(body), 566)
    limits = _read(doc.get(props), 18)
    for obj, offset in ((props, 69), (limits, 31)):
        data = doc.get(obj)
        _check(len(data) == offset + 49 and data[offset-1] == 1)
        doc.set(obj, data[:offset] + coords + data[-1:])


def fold_bodies(doc, creators, removed, solids):
    """Match both desktop body registries to the final display and history order."""
    live = [_read(doc.get(_read(doc.get(key), 155)), 84) for key in creators]
    count_live = len(live)
    active = {_read(doc.get(k), 84) for k in removed}
    discarded = set(active)
    passive = {}
    for (key, extra), (guid, data) in doc.rows.items():
        if not extra and guid.startswith('D39370') and data[5] == 1:
            parent = _read(data, 56)
            if parent in active:
                discarded.add(key)
            elif parent in live:
                passive[parent] = key
    _check(len(discarded) == 2*len(removed) and len(passive) == count_live)
    for i, (body, solid) in enumerate(zip(live, solids, strict=True), 1):
        for key, offset in ((body, 212), (passive[body], 273)):
            data = doc.get(key)
            _check(unpack_from('<I', data, offset)[0] in range(1, count_live+len(removed)+1))
            doc.set(key, data[:offset] + pack('<I', i) + data[offset+4:])
        _bounds(doc, body, solid)

    def keep(items):
        return [k for k in items if k not in discarded]
    _refs(doc, _find(doc, _MANAGER), 6, lambda items: [i for i in items if i not in removed])
    for (key, extra), (guid, data) in list(doc.rows.items()):
        if extra:
            continue
        if guid.startswith('A2EDAF') and b'BodiesRoot' in data:
            _refs(doc, key, 30, keep)
        elif guid.startswith('CD57BC'):
            n = unpack_from('<I', data, 7)[0]
            _check(n == len(removed)+count_live and len(data) >= 26+22*n)
            r = _Reader(data, 11)
            first = keep(r.refs())
            split = r.pos
            tail = len(data) - 15 - 11*n
            r = _Reader(data, tail)
            second = keep(r.refs())
            keys = live if set(first) == set(live) else [passive[k] for k in live]
            _check(first == second and set(first) == set(keys))
            doc.set(key, data[:7] + pack('<I', count_live) + refs(keys) + data[split:tail] + refs(keys) + data[r.pos:])
        elif guid.startswith(('40DCC3', '74CA45')):
            # Stream maps store raw (ASM entity key, body ID) pairs, not refs.
            start = 17 if guid.startswith('40DCC3') else 6
            count = unpack_from('<I', data, start)[0]
            end = start+4+16*count
            links = [k for _, k in (unpack_from('<QQ', data, off)
                                     for off in range(start+4, end, 16)) if k not in discarded]
            keys = [passive[k] for k in live] if start == 17 else live
            _check(count == len(removed)+count_live and set(links) == set(keys))
            pairs = b''.join(pack('<QQ', i, k) for i, k in enumerate(keys))
            doc.set(key, data[:start] + pack('<I', count_live) + pairs + data[end:])
    for key in discarded:
        row = doc.get(key)
        props = _read(row, 566 if not row[5] else 627)
        for obj in (_read(doc.get(props), 18), _read(doc.get(props), 33), props, key):
            del doc.rows[obj, False]
    for obj in removed:
        del doc.rows[obj, False]
        del doc.rows[obj, True]
