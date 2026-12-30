"""Read and re-emit the indexed objects of a desktop Design segment."""

from collections import defaultdict
from struct import pack

from UI.model.f3d_timeline import _Reader, _records


def string(value):
    data = value.encode('ascii')
    return pack('<I', len(data)) + data


def wide(value):
    data = value.encode('utf-16le')
    return pack('<I', len(data) // 2) + data


def ref(obj):
    return pack('<BQH', 1, obj, 0) if obj else b'\0'


def refs(items):
    return pack('<I', len(items)) + b''.join(map(ref, items))


class Design:
    """Preserve secondary class rows and rebuild both offset indices on write."""

    def __init__(self, meta, bulk):
        self.rows, self.roots = _records(meta, bulk)
        source = _Reader(meta)
        source.text()
        source.uint()
        source.text(wide=True)
        source.take(16)
        source.text()
        source.text()
        source.take(8)
        self.header = meta[:source.pos]
        self.classes = {}
        for _ in range(source.uint()):
            guid = source.text()
            self.classes[guid.upper()] = (guid, source.text(), source.uint(), source.text())
            source.take(source.uint() * 8)
        source.take(source.uint() * 8)
        for _ in range(2):
            source.take(source.uint() * 16)
        self.next_id = source.uint(8)
        if self.next_id <= max(obj for obj, _ in self.rows):
            raise ValueError('Invalid native object counter.')
        self.tail = meta[source.pos:]

    def allocate(self):
        obj = self.next_id
        self.next_id += 1
        return obj

    def add_class(self, guid, parent, version, module):
        if parent.upper() not in self.classes:
            raise ValueError('Missing parent in the desktop class table.')
        self.classes.setdefault(guid, (guid, parent, version, module))
        if self.classes[guid][2] != version:
            raise ValueError('Unexpected desktop class version.')

    def get(self, obj, extra=False):
        return self.rows[obj, extra][1]

    def set(self, obj, data, extra=False):
        self.rows[obj, extra] = self.rows[obj, extra][0], data

    def serialize(self):
        roster = defaultdict(list)
        codes = {guid: string(str(i)) for i, guid in enumerate(self.classes, 256)}
        indices = [[], []]
        bulk = bytearray()
        # A secondary record lies inside its primary record's span.
        for (obj, extra), (guid, data) in sorted(self.rows.items()):
            if not extra:
                roster[guid].append(obj)
            indices[extra].append(pack('<QQ', obj, len(bulk)))
            bulk.extend(codes[guid] + pack('<Q', obj) + data)
        meta = bytearray(self.header + pack('<I', len(codes)))
        for key, (guid, parent, version, module) in self.classes.items():
            meta.extend(string(guid) + string(parent) + pack('<I', version) + string(module))
            objects = sorted(roster[key])
            meta.extend(pack(f'<I{len(objects)}Q', len(objects), *objects))
        meta.extend(pack(f'<I{len(self.roots)}Q', len(self.roots), *self.roots))
        for index in indices:
            meta.extend(pack('<I', len(index)) + b''.join(index))
        meta.extend(pack('<Q', self.next_id) + self.tail)
        return bytes(meta), bytes(bulk)
