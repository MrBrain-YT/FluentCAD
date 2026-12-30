"""Synthetic design streams for the direct F3D timeline verifier."""

from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from UI.model import f3d_timeline as timeline


_DESIGN = 'FusionAssetName[Active]/FusionDesignSegmentType1/'
_META = _DESIGN + 'MetaStream.dat'
_BULK = _DESIGN + 'BulkStream.dat'
_KINDS = ['datum_plane', 'planar_sketch', 'extrude', 'fillet']
_NAMES = ['Опора', 'Контур 🛠', 'Толщина', 'Скругление']
_CLASSES = [
    'D869265F-F339-4751-A066-91D30F81FF08',
    '8DA771B7-52ED-42FC-94E2-2353FE141373',
    'DD405BC2-D673-44F0-8833-5CB2A1C186C7',
    'A07D5F17-68CB-464D-9935-BF68E98A865F',
]


def _text(value, wide=False):
    raw = value.encode('utf-16le' if wide else 'ascii')
    return pack('<I', len(raw) // (2 if wide else 1)) + raw


def _ref(obj):
    return pack('<BQH', 1, obj, 0)


def _refs(ids):
    return pack('<I', len(ids)) + b''.join(map(_ref, ids))


def _model(count=4):
    # Each operation has one child, one owner and three support links.
    ids = list(range(10, 10 + count))
    graph = [7]
    primary = {
        1: (timeline._ROOT, _text('ComponentsRoot') + bytes(10) + _text('ComponentsRoot') + _refs([2])),
        2: (timeline._COMPONENT, _ref(3) + bytes(41)),
        3: (timeline._MANAGER, bytes(6) + _refs([]) + bytes(16)
            + b''.join(map(_ref, [0, 0, 4, 5, 0, 0, 6, 0]))),
        5: (timeline._TIMELINE, bytes(6) + _ref(3) + _refs(ids)),
        6: (timeline._CONTAINER, bytes(6)),
        7: (timeline._ORIGIN, bytes(7) + _ref(2)),
        8: (timeline._PLANE, bytes(171) + _text('XY', True) + bytes(20)
            + _ref(10) + bytes(2) + _text(_NAMES[0], True)),
        9: (timeline._SKETCH, _ref(11) + bytes(4)),
    }
    extra = {
        3: (timeline._OWNER, bytes(4) + _ref(2)),
        9: (timeline._SKETCH_DATA, bytes(32) + _text(_NAMES[1], True)),
    }
    suffix = bytearray(66)
    for obj, (offset, guid) in enumerate(timeline._SUPPORT.items(), 30):
        primary[obj] = guid, b''
        suffix[66 - offset:77 - offset] = _ref(obj)
    prefixes = [bytes(12) + _ref(8), bytes(7) + _refs([]) + pack('<IB', 1, 0) + _ref(9), b'', b'']
    for i, obj in enumerate(ids):
        child = 20 + i
        graph.extend((child, obj))
        primary[child] = 'Parameter', _ref(obj)
        name = _NAMES[i] if i >= 2 else 'Geometry name takes precedence'
        fields = (_text('00000000-0000-0000-0000-000000000000', True) + bytes(3)
                  + _refs([child]) + bytes(4) + _text('Feature', True) + bytes(8) + _text(name, True))
        primary[obj] = _CLASSES[i], prefixes[i] + fields + suffix
    primary[4] = timeline._GRAPH, bytes(6) + _ref(3) + b'\x01' + _refs(graph)
    extra[6] = timeline._MEMBERS, bytes(4) + _refs(graph[::-1]) + _ref(3)
    for obj in graph:
        extra[obj] = timeline._OWNER, bytes(4) + _ref(6)
    return primary, extra


def _streams(primary, extra):
    # Deliberately store rows and classes in an order unrelated to the timeline.
    guids = sorted({guid for rows in (primary, extra) for guid, _ in rows.values()})
    codes = {guid: str(i) for i, guid in enumerate(guids, 256)}
    segment = _text('FusionDesignSegmentType')
    meta = bytearray(segment + bytes(4) + _text('', True) + bytes(16) + segment + _text('Fusion') + bytes(8))
    meta += pack('<I', len(guids))
    for guid in guids:
        ids = [obj for obj, (kind, _) in primary.items() if kind == guid]
        meta += _text(guid) + _text('') + pack('<I', timeline._VERSIONS.get(guid, 0)) + _text('Fusion')
        meta += pack('<I', len(ids)) + b''.join(pack('<Q', obj) for obj in ids)
    meta += pack('<IQ', 1, 1)
    bulk = bytearray()
    for rows in (primary, extra):
        meta += pack('<I', len(rows))
        for obj in sorted(rows, reverse=True):
            guid, data = rows[obj]
            meta += pack('<QQ', obj, len(bulk))
            bulk += _text(codes[guid]) + pack('<Q', obj) + data
    return {_META: meta + bytes(16), _BULK: bulk}


class F3DTimelineTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'Деталь.f3d'

    def write(self, entries, compression=ZIP_DEFLATED):
        with ZipFile(self.path, 'w', compression=compression) as archive:
            for name, data in entries.items():
                archive.writestr(name, data)

    def test_names_in_linked_order_including_fillet(self):
        for count in (2, 3, 4):
            with self.subTest(count=count):
                self.write(_streams(*_model(count)))
                before = self.path.read_bytes()
                self.assertEqual(timeline.verify_timeline(self.path, _KINDS[:count]), _NAMES[:count])
                self.assertEqual(self.path.read_bytes(), before)

    def test_missing_extra_or_reordered_steps(self):
        self.write(_streams(*_model(3)))
        for expected in (_KINDS, _KINDS[:2], _KINDS[:3][::-1], []):
            with self.subTest(expected=expected), self.assertRaises(ValueError):
                timeline.verify_timeline(str(self.path), expected)

    def test_distinct_features_of_same_kind_and_misleading_counter(self):
        primary, extra = _model()
        primary[13] = _CLASSES[2], primary[13][1]
        # A stale counter and an operation named "Скругление" cannot create a fillet.
        counter = pack('<I', 1) + _text('DcFilletEdgeFeatureMetaType') + pack('<Q', 9)
        guid, data = primary[3]
        primary[3] = guid, data[:10] + counter + data[14:]
        self.write(_streams(primary, extra))
        self.assertEqual(timeline.verify_timeline(self.path, _KINDS[:3] + ['extrude']), _NAMES)
        with self.assertRaises(ValueError):
            timeline.verify_timeline(self.path, _KINDS)

    def test_base_feature_cannot_pass_as_a_named_operation(self):
        primary, extra = _model()
        primary[13] = 'D7015B81-AB4D-4C89-BED7-AA4411E1964A', primary[13][1]
        self.write(_streams(primary, extra))
        with self.assertRaisesRegex(ValueError, 'Base Feature'):
            timeline.verify_timeline(self.path, _KINDS)

    def test_timeline_must_match_graph_and_all_feature_records(self):
        for ids in ([10, 11, 12], [10, 11, 13, 12], [10, 11, 12, 12]):
            primary, extra = _model()
            primary[5] = timeline._TIMELINE, bytes(6) + _ref(3) + _refs(ids)
            self.write(_streams(primary, extra))
            with self.subTest(ids=ids), self.assertRaises(ValueError):
                timeline.verify_timeline(self.path, [_KINDS[obj - 10] for obj in ids])

    def test_broken_backlinks_or_child_membership(self):
        for supplementary, obj, old, new in ((True, 3, 2, 1), (True, 6, 13, 12), (True, 10, 6, 3),
                                             (False, 9, 11, 10), (False, 8, 10, 11), (False, 20, 10, 11)):
            primary, extra = _model()
            rows = extra if supplementary else primary
            guid, data = rows[obj]
            rows[obj] = guid, data.replace(_ref(old), _ref(new))
            self.write(_streams(primary, extra))
            with self.subTest(obj=obj), self.assertRaises(ValueError):
                timeline.verify_timeline(self.path, _KINDS)

    def test_rejects_unreadable_or_unsupported_streams(self):
        entries = _streams(*_model())
        meta, bulk = entries[_META], entries[_BULK]
        for broken in ({_BULK: bulk}, {_META: meta}, {_META: meta[:-1], _BULK: bulk},
                       {_META: meta, _BULK: bulk[:40]}, {_META: meta, _BULK: b'DcSketchMetaType'}):
            self.write(broken)
            with self.assertRaises(ValueError):
                timeline.verify_timeline(self.path, _KINDS)
        self.write(entries, ZIP_STORED)
        with self.assertRaisesRegex(ValueError, 'Deflate'):
            timeline.verify_timeline(self.path, _KINDS)

    def test_duplicate_stream(self):
        entries = _streams(*_model())
        self.write(entries)
        with ZipFile(self.path, 'a', compression=ZIP_DEFLATED) as archive, self.assertWarns(UserWarning):
            archive.writestr(_META, entries[_META])
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            timeline.verify_timeline(self.path, _KINDS)

    def test_unknown_revision_and_inconsistent_bulk_header(self):
        entries = _streams(*_model())
        version = entries[_META].index(_text(timeline._TIMELINE)) + len(_text(timeline._TIMELINE)) + 4
        entries[_META][version:version + 4] = pack('<I', 999)
        self.write(entries)
        with self.assertRaisesRegex(ValueError, 'v999'):
            timeline.verify_timeline(self.path, _KINDS)
        entries = _streams(*_model())
        entries[_BULK][7:15] = pack('<Q', 999)
        self.write(entries)
        with self.assertRaisesRegex(ValueError, 'inconsistent record'):
            timeline.verify_timeline(self.path, _KINDS)

    def test_crc_failure(self):
        self.write(_streams(*_model()))
        data = bytearray(self.path.read_bytes())
        central = data.rindex(_BULK.encode()) - 46
        self.assertEqual(data[central:central + 4], b'PK\x01\x02')
        data[central + 16] ^= 1
        self.path.write_bytes(data)
        with self.assertRaises(ValueError):
            timeline.verify_timeline(self.path, _KINDS)


if __name__ == '__main__':
    unittest.main()
