"""Read and verify linked operations in supported single-component F3D streams."""

from dataclasses import dataclass
from pathlib import Path
import struct
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile
import zlib


_SEGMENT = 'FusionAssetName[Active]/FusionDesignSegmentType1/'
_LIMIT = 64 * 1024 * 1024

# Local type numbers depend on the class table in each MetaStream.
_ROOT = 'BC84911E-A581-4E51-ABE4-B0F681CFED06'
_COMPONENT = 'E03784ED-5E19-4E14-B9F2-3B07017018CD'
_ORIGIN = '5D15E992-1E93-4D79-A553-10D2624148AE'
_MANAGER = 'C3423E04-7E85-4B44-8E31-A5FA9C100052'
_TIMELINE = '2F4C1849-1A5A-4F6C-A086-8DD445CBF94B'
_GRAPH = 'B65B5682-9355-44C7-8AFC-823058C4A36B'
_CONTAINER = '3A6D1E62-99F8-4E32-BAAA-DBA0A2CFB27C'
_MEMBERS = '834C9DEF-4C39-4587-A08D-A5BD1267B7B4'
_OWNER = 'CB844AB6-240D-4FC9-9C9F-3679DC896D6F'
_SKETCH = '44A64366-4BD3-4B24-881A-F94C206E8F2D'
_SKETCH_DATA = '37AD519C-AFB3-4CE2-9E6D-E3269FC6CDB9'
_PLANE = '8D424E29-DE23-4B1F-A3AD-84C52A497D1A'
_BASE = 'D7015B81-AB4D-4C89-BED7-AA4411E1964A'
_FEATURES = {
    'D869265F-F339-4751-A066-91D30F81FF08': ('datum_plane', 2),
    '8DA771B7-52ED-42FC-94E2-2353FE141373': ('planar_sketch', 5),
    'DD405BC2-D673-44F0-8833-5CB2A1C186C7': ('extrude', 8),
    'E3849A15-2FC6-42A0-AF3A-2F1D7273B406': ('revolve', 2),
    'B6678572-C095-4DD1-9348-614677DD0B4A': ('loft', 9),
    'AE12AD3F-BB81-4B59-9D34-A599E58E4BF6': ('rectangular_pattern', 0),
    '11F1A5CE-2B57-4476-8480-6994621493C9': ('circular_pattern', 0),
    'A07D5F17-68CB-464D-9935-BF68E98A865F': ('fillet', 2),
}
_VERSIONS = {
    _ROOT: 1, _COMPONENT: 23, _ORIGIN: 1, _MANAGER: 2, _TIMELINE: 3, _GRAPH: 0,
    _CONTAINER: 0, _MEMBERS: 2, _OWNER: 1, _SKETCH: 18, _SKETCH_DATA: 4, _PLANE: 1,
    **{guid: version for guid, (_, version) in _FEATURES.items()},
}
_SUPPORT = {
    59: 'B7F34D7B-DAC4-41A5-B67D-D672537C3BFA',
    27: '5FBE538E-139B-46D4-BCAF-CC796D1E1F78',
    13: '6CCF41D5-40BE-48ED-A834-18F3EAED6C57',
}
_NULL_GUID = struct.pack('<I', 36) + '00000000-0000-0000-0000-000000000000'.encode('utf-16le')


@dataclass(frozen=True)
class SourceStep:
    name: str
    kind: str


def display_steps(rows):
    """Keep the original order and numbering or withhold the entire list."""
    steps = []
    for name, kind in rows:
        if (len(steps) >= 512 or not isinstance(name, str) or not 0 < len(name) <= 256
                or not name.isprintable() or not name.strip()):
            return ()
        steps.append(SourceStep(name, kind))
    return tuple(steps)


def _require(condition, reason):
    if not condition:
        raise ValueError(f'Invalid F3D timeline: {reason}.')


def _stream(archive, name):
    entries = [info for info in archive.infolist() if info.filename == _SEGMENT + name]
    _require(len(entries) == 1, f'missing or duplicate {name}')
    entry = entries[0]
    _require(entry.compress_type == ZIP_DEFLATED and not entry.flag_bits & 1, f'expected Deflate for {name}')
    _require(0 < entry.file_size <= _LIMIT and 0 < entry.compress_size <= _LIMIT, f'unsupported {name} size')
    data = archive.read(entry)  # ZipFile also verifies the CRC.
    _require(len(data) == entry.file_size, f'truncated {name}')
    return data


class _Reader:
    def __init__(self, data, pos=0):
        self.data = data
        self.pos = pos

    def take(self, size):
        start = self.pos
        self.pos += size
        _require(0 <= start <= self.pos <= len(self.data), 'truncated record')
        return self.data[start:self.pos]

    def uint(self, size=4):
        return int.from_bytes(self.take(size), 'little')

    def text(self, wide=False):
        size = self.uint()
        return self.take(2 * size).decode('utf-16le') if wide else self.take(size).decode('ascii')

    def ref(self):
        marker, target, suffix = struct.unpack('<BQH', self.take(11))
        _require(marker == 1 and suffix == 0, 'malformed object reference')
        return target

    def refs(self):
        return [self.ref() for _ in range(self.uint())]

    def end(self):
        _require(self.pos == len(self.data), 'unexpected trailing data')


def _records(meta, bulk):
    reader = _Reader(meta)
    _require(reader.text() == 'FusionDesignSegmentType', 'unknown segment')
    reader.uint()
    reader.text(wide=True)
    reader.take(16)
    _require(reader.text() == 'FusionDesignSegmentType' and reader.text() == 'Fusion', 'unknown metadata')
    reader.take(8)
    classes = {}
    declared = {}
    for code in range(256, 256 + reader.uint()):
        guid = classes[code] = reader.text().upper()
        reader.text()  # Parent class
        version = reader.uint()
        _require(_VERSIONS.get(guid, version) == version, f'unsupported class {guid} v{version}')
        reader.text()  # Module
        for _ in range(reader.uint()):
            obj = reader.uint(8)
            _require(obj not in declared, f'duplicate object {obj}')
            _require(guid != _BASE, 'Base Feature in direct history')
            declared[obj] = code
    roots = [reader.uint(8) for _ in range(reader.uint())]

    # Supplementary records share the primary object's ID but have their own class.
    offsets = {}
    for extra in (False, True):
        for _ in range(reader.uint()):
            obj, pos = reader.uint(8), reader.uint(8)
            _require(obj in declared and (obj, extra) not in offsets, f'bad object index {obj}')
            offsets[obj, extra] = pos
    _require({obj for obj, extra in offsets if not extra} == declared.keys(), 'incomplete primary index')
    reader.take(12)
    for _ in range(reader.uint()):
        reader.text()
        reader.uint()
    reader.end()

    ordered = sorted((pos, key) for key, pos in offsets.items())
    _require(ordered and ordered[0][0] == 0 and ordered[-1][0] < len(bulk), 'invalid record offsets')
    records = {}
    for index, (pos, (obj, extra)) in enumerate(ordered):
        end = ordered[index + 1][0] if index + 1 < len(ordered) else len(bulk)
        row = _Reader(bulk[pos:end])
        token = row.text()
        _require(token.isdigit() and len(token) <= 9, 'bad type code')
        code = int(token)
        _require(code in classes and (extra or code == declared[obj]) and row.uint(8) == obj,
                 f'inconsistent record {obj}')
        records[obj, extra] = classes[code], row.data[row.pos:]
    return records, roots


def _data(records, obj, guid, *, extra=False):
    record = records.get((obj, extra))
    _require(record and record[0] == guid, f'missing or mistyped object {obj}')
    return record[1]


def _owner(records, obj):
    owner = _Reader(_data(records, obj, _OWNER, extra=True), 4)
    target = owner.ref()
    owner.end()
    return target


def _manager_links(records, roots, types):
    _require(all(obj in types for obj in roots), 'missing root object')
    roots = [obj for obj in roots if types[obj] == _ROOT]
    _require(len(roots) == 1, 'expected one component root')
    root = _Reader(_data(records, roots[0], _ROOT))
    root.text()
    root.take(10)
    root.text()
    components = root.refs()
    _require(len(components) == 1, 'expected one component')
    component = components[0]
    part = _data(records, component, _COMPONENT)
    manager = _Reader(part, len(part) - 52).ref()
    _require(_owner(records, manager) == component, 'broken component backlink')
    control = _Reader(_data(records, manager, _MANAGER), 6)
    _require(all(obj in types for obj in control.refs()), 'broken manager link')
    # Counters are naming metadata. Only linked features establish history.
    counters = set()
    for _ in range(control.uint()):
        key = control.text()
        _require(key not in counters, 'duplicate feature counter')
        counters.add(key)
        control.uint(8)
    control.take(12)
    links = [control.ref() for _ in range(8)]
    control.end()
    return component, manager, links[2], links[3], links[6]


def _timeline(records, roots):
    types = {obj: guid for (obj, extra), (guid, _) in records.items() if not extra}
    component, manager, graph, timeline, container = _manager_links(records, roots, types)
    steps = _Reader(_data(records, timeline, _TIMELINE), 6)
    _require(steps.ref() == manager, 'broken timeline owner')
    ids = steps.refs()
    steps.end()
    _require(ids and len(ids) == len(set(ids)), 'empty or duplicate timeline entries')
    features = {obj: _FEATURES[guid][0] for obj, guid in types.items() if guid in _FEATURES}
    _require(set(ids) == features.keys(), 'missing or unsupported timeline entries')

    nodes = _Reader(_data(records, graph, _GRAPH), 6)
    _require(nodes.ref() == manager, 'broken graph owner')
    nodes.take(1)
    graph_ids = nodes.refs()
    nodes.end()
    _data(records, container, _CONTAINER)
    members = _Reader(_data(records, container, _MEMBERS, extra=True), 4)
    listed = members.refs()
    _require(members.ref() == manager, 'broken container owner')
    members.end()
    _require(graph_ids and len(set(graph_ids)) == len(graph_ids) == len(listed)
             and set(graph_ids) == set(listed), 'graph membership mismatch')
    _require([obj for obj in graph_ids if obj in features] == ids, 'feature graph order mismatch')
    origin = _data(records, graph_ids[0], _ORIGIN)
    _require(_Reader(origin, 7).ref() == component, 'wrong graph component')
    children = {obj: set() for obj in ids}
    for obj in graph_ids:
        _require(obj in types and _owner(records, obj) == container, f'wrong container for object {obj}')
        if obj != graph_ids[0] and obj not in features:
            data = records[obj, False][1]
            parent = _Reader(data, len(data) - 11).ref()
            _require(parent in features, f'bad parent for graph node {obj}')
            children[parent].add(obj)
    return [(obj, features[obj], children[obj]) for obj in ids]


def _feature_name(records, obj, kind, children):
    data = records[obj, False][1]
    for distance, guid in _SUPPORT.items():
        _data(records, _Reader(data, len(data) - distance).ref(), guid)
    pos = data.find(_NULL_GUID)
    _require(pos >= 0, f'unknown feature layout at object {obj}')
    fields = _Reader(data, pos + len(_NULL_GUID) + 3)
    targets = fields.refs()
    _require(targets and len(targets) == len(children) and set(targets) == children,
             f'inconsistent child links at feature {obj}')
    fields.uint()
    label = fields.text(wide=True)
    fields.uint(8)  # Serial number
    name = fields.text(wide=True)
    _require(fields.pos == len(data) - 66, f'unknown name layout at feature {obj}')

    # Sketch and plane names belong to the linked geometry.
    if kind == 'planar_sketch':
        sketch = _Reader(data, 7)
        _require(set(sketch.refs()) <= children, 'invalid sketch parameters')
        _require(sketch.uint() == 1 and sketch.uint(1) == 0, 'unknown sketch layout')
        geom = sketch.ref()
        shape = _data(records, geom, _SKETCH)
        _require(_Reader(shape, len(shape) - 15).ref() == obj, 'sketch backlink mismatch')
        name = _Reader(_data(records, geom, _SKETCH_DATA, extra=True), 32).text(wide=True)
    elif kind == 'datum_plane':
        geom = _Reader(data, 12).ref()
        plane = _Reader(_data(records, geom, _PLANE), 171)
        plane.text(wide=True)
        plane.take(20)
        _require(plane.ref() == obj, 'plane backlink mismatch')
        plane.take(2)
        name = plane.text(wide=True)
    return name or label


def source_steps(streams):
    """Best-effort display metadata from the ZIP-validated Design streams only."""
    if not streams or len(streams[0]) > 4 * 1024 * 1024:
        return ()
    try:
        records, roots = _records(*streams)
        steps = _timeline(records, roots)
        if len(steps) > 512:
            return ()
        return display_steps((_feature_name(records, *step), step[1]) for step in steps)
    except (ValueError, KeyError, IndexError, struct.error):
        # A different serializer or an inconsistent link must not prevent
        # recovery of the independently decoded solid.
        return ()


def verify_timeline(path: str | Path, expected: list[str]) -> list[str]:
    """Return display names in timeline order, raising ValueError on any mismatch.

    Checks the direct writer's design streams only. Geometry is not recomputed.
    """
    try:
        with ZipFile(path) as archive:
            records, roots = _records(_stream(archive, 'MetaStream.dat'), _stream(archive, 'BulkStream.dat'))
        steps = _timeline(records, roots)
        kinds = [kind for _, kind, _ in steps]
        _require(kinds == expected, f'expected {expected}, found {kinds}')
        return [_feature_name(records, *step) for step in steps]
    except (OSError, EOFError, BadZipFile, RuntimeError, struct.error, zlib.error, UnicodeError) as exc:
        raise ValueError('Cannot read the F3D timeline.') from exc
