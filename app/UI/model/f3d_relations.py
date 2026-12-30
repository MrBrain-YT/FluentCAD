"""Native MSketch relations for the direct F3D writer."""

from collections import defaultdict
from struct import pack, pack_into, unpack_from

from UI.model.f3d_timeline import _Reader

_RELATION = '60403D47-0C49-49B0-BDE8-1679608164A2'
_MASK = {'horizontal': 64, 'vertical': 128, 'perpendicular': 32, 'coincident': 1}


def _ref(obj):
    return pack('<BQH', 1, obj, 0)


def relation_data(owner, mask, operands):
    row = bytearray(pack('<IBI', 0, 1, len(operands)))
    for member in sorted(operands):
        row.extend(_ref(member) + pack('<I', 0))
    row.extend(pack('<BI', 1, 1))
    for label in (b'EntityGenesis', b'IntrinsicMetaTypeuint64'):
        row.extend(pack('<I', len(label)) + label)
    row.extend(pack('<Q', 2) + _ref(owner) + pack('<QI', mask, len(operands)))
    return row + b''.join(map(_ref, operands)) + b'\x00'


def _row(code, obj, owner, mask, operands):
    return pack('<I', len(code)) + code + pack('<Q', obj) + relation_data(owner, mask, operands)


def _insert(data, pos, count, entries, width):
    pack_into('<I', data, pos, count + len(entries))
    end = pos + 4 + width * count
    data[end:end] = b''.join(entries)


def add_relations(meta, bulk, relations):
    """Extend both the class roster and the record indices of a v3 layout."""
    if not relations:
        return meta, bulk
    reader = _Reader(meta, meta.index(pack('<II', 1234, 8)) + 16)
    reader.text()
    reader.text()
    reader.take(8)
    roster = None
    for code in range(256, 256 + reader.uint()):
        guid = reader.text().upper()
        reader.text()
        version = reader.uint()
        reader.text()
        pos = reader.pos
        count = reader.uint()
        reader.take(8*count)
        if guid == _RELATION and version == 3:
            roster = pos, count, str(code).encode('ascii')
    if not roster:
        raise ValueError('Missing MSketch relation class.')
    reader.take(reader.uint()*8)
    index = reader.pos
    primary = reader.uint()
    offsets = {}
    # Absolute BulkStream addresses occur in both tables.
    entries = []
    for count in (primary, None):
        for _ in range(reader.uint() if count is None else count):
            obj = reader.uint(8)
            entries.append((reader.pos, reader.uint(8)))
            if count is not None:
                offsets[obj] = entries[-1][1]
    next_position = reader.pos
    first = reader.uint(8)
    if first <= max(offsets):
        raise ValueError('Invalid native object counter.')
    meta, bulk = bytearray(meta), bytearray(bulk)
    new_members = defaultdict(list)
    rows = []
    roster_pos, size, code = roster
    for obj, (owner, kind, operands) in enumerate(relations, first):
        if owner not in offsets or any(x not in offsets for x in operands):
            raise ValueError('Unknown relation target.')
        new_members[owner].append(_ref(obj))
        rows.append((obj, _row(code, obj, owner, _MASK[kind], operands)))
    # Container v18 has a UTF-16 identifier followed by two uints and a
    # list of reference records. Preserve all pre-existing relations.
    for owner in sorted(new_members, key=offsets.get, reverse=True):
        pos = offsets[owner] + 100
        count, = unpack_from('<I', bulk, pos)
        _insert(bulk, pos, count, new_members[owner], 11)
        delta = len(new_members[owner])*11
        for address, start in entries:
            if start > pos:
                current, = unpack_from('<Q', meta, address)
                pack_into('<Q', meta, address, current+delta)
    index_entries = []
    for obj, row in rows:
        index_entries.append(pack('<QQ', obj, len(bulk)))
        bulk.extend(row)
    pack_into('<Q', meta, next_position, first+len(rows))
    _insert(meta, index, primary, index_entries, 16)
    _insert(meta, roster_pos, size, [pack('<Q', obj) for obj, _ in rows], 8)
    return bytes(meta), bytes(bulk)
