"""Translate cadmpeg 0.7.19 stored solid records to desktop Fusion ASM.

This is a writer for one generated Base Feature, not a general ASM reader.
Both the display and history streams need actual desktop records. Changing
the signature alone would leave incompatible entity and history layouts.
"""

from collections import defaultdict
from struct import pack, unpack_from


_INT, _REF, _ENUM = 4, 12, 21
_IDENT, _WORD, _END = 13, 14, 17
_FALSE = (11, b'')
_SIZES = {2: 1, 3: 2, _INT: 8, 5: 4, 6: 8, 10: 0, 11: 0, _REF: 8, 15: 0, 16: 0,
          _END: 0, 19: 24, 20: 24, _ENUM: 8, 22: 16, 23: 8}
_LENGTHS = {7: 1, 8: 2, 9: 8, _IDENT: 1, _WORD: 1, 18: 8}
_ARITY = {
    'asmheader': 1, 'body': 6, 'region': 6, 'shell': 8, 'face': 10, 'loop': 6,
    'coedge': 11, 'tedge': 14, 'tvertex': 10, 'point': 4,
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


def _entities(records):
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
        elif name == 'tedge':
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
            if len(fields) not in (16, 17) or fields[5] != (7, b'generic_tag_attrib_def'):
                raise ValueError('Unexpected ASM attribute.')
            if len(fields) == 17:
                fields[-2] = _integer(abs(_number(fields[-2], _INT)))
        elif name == 'coedge':
            fields[-1] = _ref(-1)
        elif name == 'tedge':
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


def _history(out, records, indices, bodies):
    # The Base Feature creates all the entities in one bulletin board.
    # History pointers to states are separate from pointers to geometry.
    if [name for name, _ in records] != [_HISTORY, 'delta_state', 'delta_state', _HISTORY_END]:
        raise ValueError('Unexpected ASM history section.')
    header, created, empty, tail = (fields for _, fields in records)
    if (len(header) != 9 or header[0] != (_IDENT, b'history_stream') or len(empty) != 11 or tail
            or len(created) < 15 or (len(created) - 15) % 3):
        raise ValueError('Unexpected ASM history layout.')
    header[4] = _integer(bodies)
    _write(out, _HISTORY, header)
    changes = created[:12]
    for pos in range(12, len(created) - 3, 3):
        flag, old, new = created[pos:pos+3]
        if _number(flag, _INT) != 1 or _number(old) != -1:
            raise ValueError('Expected creation of a new ASM entity.')
        entity = _number(new)
        if entity in indices and entity > 0:
            changes.extend((flag, old, _ref(indices[entity])))
    if len(changes) != 12 + 3 * (len(indices) - 2):
        raise ValueError('Missing ASM history entries.')
    _write(out, 'delta_state', changes + created[-3:])
    _write(out, 'delta_state', empty)
    out.extend(_name(_HISTORY_END))


def desktop_solid(data, *, history):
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
    entities = _entities(records[:boundary])
    bodies = sum(name == 'body' for name, _ in entities.values())
    if not bodies:
        raise ValueError('Empty ASM model.')
    out = bytearray(b'ASM BinaryFile4' + pack('<4I', 23100, 0, bodies+1, flags))
    out.extend(header.replace(platform, b'\x14ASM 231.6.3.65535 NT'))
    indices = {key: i for i, key in enumerate(entities)}
    indices[-1] = -1
    for name, fields in entities.values():
        _write(out, name, fields, indices)
    if history:
        _history(out, records[boundary:], indices, bodies)
    out.extend(_name(_DATA_END))
    return bytes(out)
