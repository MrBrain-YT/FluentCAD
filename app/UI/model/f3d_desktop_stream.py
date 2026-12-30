"""Bounded edits of cadmpeg's indexed Fusion design segment.

The class numbers are local to the segment. Both indices address BulkStream
absolutely. Supplementary records can have a different type from their owner.
"""

from dataclasses import dataclass
from struct import pack, pack_into, unpack_from


BODY_TRACKING = '5988EB6C-011B-4012-B500-089A713F57BF'
BODY_NODE = 'D26351F0-5940-4D23-AA20-2C35475A6D9E'
_BASE_PARENT = '2FCB0587-233E-449B-9724-9AAE5AA23647'


def require(ok, message):
    if not ok:
        raise ValueError(f'Unsupported or inconsistent F3D history: {message}.')


def uint(data, pos):
    require(0 <= pos <= len(data)-4, 'truncated integer')
    return unpack_from('<I', data, pos)[0]


def reference(data, pos):
    require(0 <= pos <= len(data)-11, 'truncated object reference')
    tag, row, end = unpack_from('<BQH', data, pos)
    require((tag, end) == (1, 0), 'object reference')
    return row


def wide(data, pos):
    end = pos + 4 + 2 * uint(data, pos)
    require(end <= len(data), 'truncated text')
    return data[pos+4:end].decode('utf-16le'), end


@dataclass(frozen=True)
class _Class:
    code: int
    parent: str
    version: int
    module: str
    rows: tuple[int, ...]
    start: int
    version_pos: int
    end: int


class Design:
    def __init__(self, meta, bulk):
        self.meta = bytearray(meta)
        self.classes = {}
        self.types = {}
        self.primary = {}
        self.secondary = {}
        self.extra_types = {}
        self._cuts = []
        self._pos = 0

        require(self._text() == 'FusionDesignSegmentType' and self._number() == 0, 'design segment')
        _, self._pos = wide(meta, self._pos)
        require(self._number() == 1234 and self._number() == 8, 'stream version')
        self._pos += 8
        require(self._text() == 'FusionDesignSegmentType' and self._text() == 'Fusion'
                and self._number() == 1 and self._number() == 0, 'design metadata')
        count_pos = self._pos
        codes = {}
        for index in range(self._number()):
            start = self._pos
            guid = self._text().upper()
            parent = self._text().upper()
            version_pos = self._pos
            version, module = self._number(), self._text()
            rows = tuple(self._number(8) for _ in range(self._number()))
            require(guid not in self.classes, 'duplicate class')
            code = 256 + index
            codes[code] = guid
            self.classes[guid] = _Class(code, parent, version, module, rows, start, version_pos, self._pos)
            for row in rows:
                require(row not in self.types, f'duplicate object {row}')
                self.types[row] = guid
        roots = {self._number(8) for _ in range(self._number())}
        offsets = []
        for extra in (False, True):
            seen = set()
            for _ in range(self._number()):
                row = self._number(8)
                require(row in self.types and row not in seen, f'bad index for object {row}')
                seen.add(row)
                offsets.append((self._pos, self._number(8), row, extra))
        require(self._number(8) > max(self.types, default=-1) and meta[self._pos:] == bytes(8),
                'record counter or migration table')

        self._order = sorted(offsets, key=lambda item: item[1])
        require(self._order and self._order[0][1] == 0, 'unindexed bulk data')
        end = len(bulk)
        live = set()
        for _, pos, row, extra in reversed(self._order):
            require(pos + 15 <= end, 'invalid bulk offsets')
            record = bulk[pos:end]
            require(uint(record, 0) == 3 and record[4:7].isdigit()
                    and unpack_from('<Q', record, 7)[0] == row, f'header for object {row}')
            code = int(record[4:7])
            require(code in codes, 'unregistered record class')
            live.add(code)
            if extra:
                self.secondary[row] = record
                self.extra_types[row] = codes[code]
            else:
                require(codes[code] == self.types[row], f'class for object {row}')
                self.primary[row] = record
            end = pos
        require(roots <= self.primary.keys() and self.secondary.keys() <= self.primary.keys(),
                'unresolved root or supplementary record')

        # 0.7.19 reserves a Base Feature tracking slot immediately before
        # each additional result node, even when it emits no such record.
        missing = self.types.keys() - self.primary.keys()
        if missing:
            cls = self.schema(BODY_TRACKING, 2, 'Fusion')
            require(missing == set(cls.rows) == {row-1 for row in self.rows(BODY_NODE)[1:]}
                    and cls.code not in live
                    and all(pack('<BQH', 1, row, 0) not in bulk for row in missing),
                    'missing primary record')
            start = cls.end - len(cls.rows)*8
            pack_into('<I', self.meta, start-4, 0)
            self._cuts.append((start, cls.end))

        # Only prune the unused leaf beyond all live codes. The tracking
        # class above can occur in the middle, so its slot stays in place.
        if _BASE_PARENT in self.classes:
            cls = self.classes[_BASE_PARENT]
            require(not cls.rows and cls.code > max(live)
                    and all(c.parent != _BASE_PARENT for c in self.classes.values()),
                    'live Base Feature type')
            self._cuts.append((cls.start, cls.end))
            pack_into('<I', self.meta, count_pos, len(self.classes)-1)

    def _number(self, width=4):
        pos = self._pos
        self._pos += width
        require(self._pos <= len(self.meta), 'truncated metadata')
        return int.from_bytes(self.meta[pos:self._pos], 'little')

    def _text(self):
        size = self._number()
        start = self._pos
        self._pos += size
        require(self._pos <= len(self.meta), 'truncated class name')
        return self.meta[start:self._pos].decode('ascii')

    def rows(self, guid):
        cls = self.classes.get(guid)
        return cls.rows if cls else ()

    def schema(self, guid, version, module, *, desktop=None):
        cls = self.classes.get(guid)
        require(cls and (cls.version, cls.module) == (version, module), f'class {guid}')
        if desktop is not None:
            pack_into('<I', self.meta, cls.version_pos, desktop)
        return cls

    def linked(self, data, pos, guid):
        row = reference(data, pos)
        require(self.types.get(row) == guid and row in self.primary, f'link to {guid}')
        return row

    def serialize(self):
        bulk = bytearray()
        meta = bytearray(self.meta)
        for pointer, _, row, extra in self._order:
            pack_into('<Q', meta, pointer, len(bulk))
            bulk.extend((self.secondary if extra else self.primary)[row])
        for start, end in sorted(self._cuts, reverse=True):
            del meta[start:end]
        return bytes(meta), bytes(bulk)
