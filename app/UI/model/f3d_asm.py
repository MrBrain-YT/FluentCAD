"""Translate cadmpeg 0.7.19 stored solid records to desktop Fusion ASM.

This writer handles a generated Base Feature or independent extrusions.
Both the display and history streams need actual desktop records. Changing
the signature alone would leave incompatible entity and history layouts.
"""

from collections import Counter, defaultdict
from struct import pack, unpack_from


_INT, _REF, _ENUM = 4, 12, 21
_IDENT, _WORD, _END = 13, 14, 17
_FALSE = (11, b'')
_SIZES = {2: 1, 3: 2, _INT: 8, 5: 4, 6: 8, 10: 0, 11: 0, _REF: 8, 15: 0, 16: 0,
          _END: 0, 19: 24, 20: 24, _ENUM: 8, 22: 16, 23: 8}
_LENGTHS = {7: 1, 8: 2, 9: 8, _IDENT: 1, _WORD: 1, 18: 8}
_ARITY = {
    'asmheader': 1, 'body': 6, 'region': 6, 'shell': 8, 'face': 10, 'loop': 6,
    'coedge': 11, 'tedge': 14, 'tvertex': 10, 'edge': 11, 'vertex': 6, 'point': 4,
    'straight-curve': 5, 'ellipse-curve': 7, 'plane-surface': 7,
    'cone-surface': 17, 'torus-surface': 13, 'sphere-surface': 12,
}
_HISTORY = 'Begin-of-ASM-History-Data'
_HISTORY_END = 'End-of-ASM-History-Section'
_DATA_END = 'End-of-ASM-data'


class UnsupportedGeometry(ValueError):
    """Geometry outside the desktop analytic solid profile."""


def _records(data, offset):
    """Read typed records, including unaligned binary numbers and counted strings."""
    fields = []
    words = []
    reading_name = True
    while offset < len(data):
        tag = data[offset]
        offset += 1
        if tag in _LENGTHS:
            width = _LENGTHS[tag]
            size = int.from_bytes(data[offset:offset+width], 'little')
            offset += width
        else:
            size = _SIZES.get(tag)
        if size is None or offset + size > len(data):
            raise ValueError('Invalid ASM field.')
        payload = data[offset:offset+size]
        offset += size
        if reading_name:
            if tag not in (_IDENT, _WORD) or not payload:
                raise ValueError('Missing ASM record name.')
            words.append(payload.decode('ascii'))
            reading_name = tag == _WORD
        elif tag == _END:
            yield '-'.join(words), fields
            fields, words, reading_name = [], [], True
        else:
            fields.append((tag, payload))
    if words != ['End', 'of', 'ASM', 'data'] or fields or reading_name:
        raise ValueError('Incomplete ASM stream.')


def _number(field, expected=_REF):
    if field[0] != expected:
        raise ValueError('Unexpected ASM field type.')
    return int.from_bytes(field[1], 'little', signed=True)


def _integer(value, tag=_INT):
    return tag, pack('<i', value)


def _ref(index):
    return _integer(index, _REF)


def _name(text):
    words = text.encode('ascii').split(b'-')
    return b''.join(bytes((_IDENT if i == len(words)-1 else _WORD, len(word))) + word
                    for i, word in enumerate(words))


def _write(out, name, fields, indices=None):
    out.extend(_name(name))
    for tag, data in fields:
        out.append(tag)
        if tag in (_INT, _REF, _ENUM):
            value = int.from_bytes(data, 'little', signed=True)
            if tag == _REF and indices is not None:
                if value not in indices:
                    raise ValueError('Unresolved ASM entity reference.')
                value = indices[value]
            if not -(2**31) <= value < 2**31:
                raise ValueError('ASM index out of range.')
            data = pack('<i', value)
        elif tag in _LENGTHS:
            out.extend(len(data).to_bytes(min(4, _LENGTHS[tag]), 'little'))
        out.extend(data)
    out.append(_END)


def _sketch_attribute(records, index, fields):
    """The attribute and its owning coedge must point at one another."""
    owner = _number(fields[4])
    if (len(fields) != 10 or fields[9][0] != 7
            or [_number(f, _INT) for f in fields[6:9]] != [1, 1, 3]
            or any(_number(fields[j]) != -1 for j in (0, 2, 3))
            or _number(fields[1], _INT) != -1 or not 0 <= owner < len(records)
            or records[owner][0] != 'coedge' or _number(records[owner][1][0]) != index):
        raise ValueError('Invalid ASM sketch attribute or coedge link.')
    return fields[9][1]


def _entities(records, sketch_tags=None):
    """Find the analytic carriers and rebuild edge to coedge back-references."""
    uses = defaultdict(list)
    carriers = set()
    for i, (name, fields) in enumerate(records):
        if name in ('pcurve', 'intcurve-curve', 'ATTRIB_CUSTOM-attrib'):
            continue
        if name not in _ARITY:
            raise UnsupportedGeometry(name)
        if len(fields) != _ARITY[name]:
            raise ValueError('Unexpected ASM entity layout.')
        if name == 'coedge':
            uses[_number(fields[6])].append(i)
        elif name == 'face':
            carriers.add(_number(fields[7]))
        elif name in ('tedge', 'edge'):
            carriers.add(_number(fields[8]))

    kept = {}
    for i, (name, fields) in enumerate(records):
        # UV helper curves in the source are not desktop intersection curves.
        # Analytic faces use their 3D trimming edges. Never drop a 3D spline.
        if name == 'pcurve' or (name.endswith(('-curve', '-surface')) and i not in carriers):
            continue
        if name == 'intcurve-curve':
            raise UnsupportedGeometry(name)
        if name == 'asmheader':
            fields = [_ref(-1), _integer(-1), *fields]
        elif name == 'region':
            name = 'lump'
        elif name == 'ATTRIB_CUSTOM-attrib':
            if sketch_tags is not None and fields[5:6] == [(7, b'sketch_attrib_def')]:
                sketch_tags[i] = _sketch_attribute(records, i, fields)
            elif len(fields) not in (16, 17) or fields[5] != (7, b'generic_tag_attrib_def'):
                raise ValueError('Unexpected ASM attribute.')
            if len(fields) == 17:
                fields[-2] = _integer(abs(_number(fields[-2], _INT)))
        elif name == 'coedge':
            fields[-1] = _ref(-1)
        elif name in ('tedge', 'edge'):
            linked = uses[i]
            pole = _number(fields[8]) == -1 and _number(fields[3]) == _number(fields[5])
            if len(linked) != (1 if pole else 2):
                raise UnsupportedGeometry('non-manifold edge')
            for j in linked:
                partner = _number(records[j][1][5])
                if partner != (-1 if pole else linked[1] if j == linked[0] else linked[0]):
                    raise ValueError('Inconsistent ASM edge partners.')
            name, fields = 'edge', fields[:11]
            fields[7] = _ref(linked[0])
        elif name == 'tvertex':
            name, fields = 'vertex', fields[:6]
        elif name == 'plane-surface':
            fields.extend([_FALSE] * 4)  # unrestricted u and v
        elif name in ('straight-curve', 'ellipse-curve'):
            fields.extend([_FALSE, _FALSE])
        kept[i] = name, fields
    return kept


def _history(out, records, indices, model, profiles, sketch_tags):
    """Remap entity insertions on every board, leaving state links in node order."""
    count = 1 if profiles is None else len(profiles)
    if [name for name, _ in records] != [_HISTORY, *(['delta_state'] * (count + 1)), _HISTORY_END]:
        raise ValueError('Unexpected ASM history section.')
    header, *states, tail = (fields for _, fields in records)
    if (len(header) != 9 or header[0] != (_IDENT, b'history_stream') or tail
            or any(len(fields) < 11 for fields in states)):
        raise ValueError('Unexpected ASM history layout.')
    nodes = {_number(fields[0], _INT): i for i, fields in enumerate(states)}
    head = 2 + count
    if (nodes.keys() != set(range(2, head + 1))
            or [_number(f, _INT) for f in header[1:4]] != [head, head, 0]
            or [_number(f) for f in header[5:]] != [-1, nodes[head], nodes[2], -1]):
        raise ValueError('Invalid ASM state index.')
    header[4] = _integer(sum(name == 'body' for name, _ in model))
    _write(out, _HISTORY, header)
    created = set()
    for state, node in nodes.items():
        fields = states[node]
        links = [nodes.get(state + 1, -1), nodes.get(state - 1, -1), node, -1, 0]
        if [_number(f) for f in fields[3:8]] != links or fields[8] != _FALSE:
            raise ValueError('Invalid ASM state links.')
        if state == 2:
            if len(fields) != 11 or any(_number(f, _INT) for f in fields[9:]):
                raise ValueError('Invalid ASM root state.')
            _write(out, 'delta_state', fields)
            continue
        if (len(fields) < 15 or (len(fields) - 15) % 3
                or _number(fields[9], _INT) != 1 or _number(fields[10]) != node
                or _number(fields[11], _INT) != 2 or any(_number(f, _INT) for f in fields[-3:])):
            raise ValueError('Invalid ASM insertion board.')
        changes = fields[:12]
        tags = Counter()
        bodies = 0
        for pos in range(12, len(fields) - 3, 3):
            flag, old, new = fields[pos:pos+3]
            entity = _number(new)
            if (_number(flag, _INT) != 1 or _number(old) != -1 or entity in created
                    or not 0 < entity < len(model)):
                raise ValueError('Expected creation of a new ASM entity.')
            created.add(entity)
            bodies += model[entity][0] == 'body'
            if entity in indices:
                changes.extend((flag, old, _ref(indices[entity])))
            if sketch_tags and entity in sketch_tags:
                tags[sketch_tags[entity]] += 1
        if profiles is not None and (bodies != 1 or tags != Counter(profiles[state-3])):
            raise ValueError('ASM history attributes disagree with extrusion profile.')
        _write(out, 'delta_state', changes + fields[-3:])
    if len(created) != len(model) - 1:
        raise ValueError('Missing ASM history entries.')
    out.extend(_name(_HISTORY_END))


def desktop_solid(data, *, history, profiles=None, offsets=None):
    """Emit the Windows-compatible 32-bit record layout, keeping double precision."""
    flags = 3 if history else 2
    if (len(data) < 47 or not data.startswith(b'ASM BinaryFile8')
            or unpack_from('<QQQQ', data, 15) != (23100, 0, 7, flags)):
        raise ValueError('Unknown ASM version.')
    offset = data.index(b'\r\x09asmheader', 47)
    header = data[47:offset]
    platform = b'\x15ASM 231.6.3.65535 OSX'
    if header.count(platform) != 1:
        raise ValueError('Unexpected ASM platform.')
    records = list(_records(data, offset))
    boundary = next((i for i, (name, _) in enumerate(records) if name == _HISTORY), len(records))
    if not records or records[0][0] != 'asmheader' or (boundary < len(records)) != history:
        raise ValueError('Unexpected ASM stream type.')
    sketch_tags = {} if profiles is not None else None
    entities = _entities(records[:boundary], sketch_tags)
    if offsets:
        # Both ASM streams use the same carrier IDs. Only point fields
        # move. Directions, axes, angles and scalar lengths stay local.
        for obj, (_, fields) in entities.items():
            for i, (tag, raw) in enumerate(fields):
                if tag == 19:
                    xyz = unpack_from('<3d', raw)
                    fields[i] = tag, pack('<3d', *(x+y for x, y in zip(xyz, offsets[obj], strict=True)))
    bodies = sum(name == 'body' for name, _ in entities.values())
    if not bodies:
        raise ValueError('Empty ASM model.')
    if profiles is not None:
        expected = Counter(tag for profile in profiles for tag in profile)
        if bodies != len(profiles) or Counter(sketch_tags.values()) != expected:
            raise ValueError('ASM bodies or attributes disagree with extrusion profiles.')
    out = bytearray(b'ASM BinaryFile4' + pack('<4I', 23100, 0, bodies+1, flags))
    out.extend(header.replace(platform, b'\x14ASM 231.6.3.65535 NT'))
    indices = {key: i for i, key in enumerate(entities)}
    indices[-1] = -1
    for name, fields in entities.values():
        _write(out, name, fields, indices)
    if history:
        _history(out, records[boundary:], indices, records[:boundary], profiles, sketch_tags)
    out.extend(_name(_DATA_END))
    return bytes(out)
