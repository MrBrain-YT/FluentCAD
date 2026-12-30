"""Desktop packaging, with optional end-to-end checks using the local codec."""

import json
from pathlib import Path
from struct import pack, pack_into
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from UI.model import f3d_asm as asm, f3d_container as container, f3d_desktop as desktop
from UI.model.f3d_desktop_stream import BODY_NODE, BODY_TRACKING, Design, reference, uint, wide
from UI.model.f3d_timeline import verify_timeline
from UI.model.f3d_validation import validate_f3d
from UI.model.fusion_f3d import _base_feature, _convert, _executable


def _text(value, encoding='ascii'):
    raw = value.encode(encoding)
    return pack('<I', len(raw) // (2 if encoding == 'utf-16le' else 1)) + raw


def _wide(value):
    return _text(value, 'utf-16le')


def _streams():
    """Two bodies plus the unused tracking slot cadmpeg reserves for the second."""
    kind = _text('FusionDesignSegmentType')
    meta = bytearray(kind + bytes(4) + _wide('') + pack('<4I', 1234, 8, 36, 0)
                     + kind + _text('Fusion') + pack('<III', 1, 0, 3))
    for guid, ids in ((BODY_NODE, [100, 110]), (BODY_TRACKING, [109]), ('Parent', [])):
        meta.extend(_text(guid) + _text('') + pack('<I', 2) + _text('Fusion'))
        meta.extend(pack(f'<I{len(ids)}Q', len(ids), *ids))
    # Interleave the supplementary data and reverse the primary index.
    bulk = bytearray()
    for row, code in ((100, '256'), (100, '258'), (110, '256')):
        bulk.extend(_text(code) + pack('<Q', row) + b'abc')
    meta.extend(pack('<IIQQQQIQQ', 0, 2, 110, 36, 100, 0, 1, 100, 18))
    meta.extend(pack('<QII', 111, 0, 0))
    return meta, bulk


class DesktopStreamsTest(unittest.TestCase):
    def test_interleaved_indices_and_unused_tracking_slot(self):
        meta, bulk = _streams()
        design = Design(meta, bulk)
        design.primary[100] += b'longer'
        design.secondary[100] = design.secondary[100][:-1]
        new = Design(*design.serialize())
        self.assertEqual(new.rows(BODY_TRACKING), ())
        self.assertEqual(new.primary, design.primary)
        self.assertEqual(new.secondary, design.secondary)
        self.assertEqual(new.extra_types[100], 'PARENT')

    def test_invalid_missing_records_and_aliasing(self):
        meta, bulk = _streams()
        for pos, value in ((-24, 0), (-44, 37), (-36, 109)):
            with self.subTest(pos=pos), self.assertRaises(ValueError):
                bad = meta.copy()
                pack_into('<Q', bad, pos, value)
                Design(bad, bulk)
        with self.assertRaisesRegex(ValueError, 'missing primary'):
            Design(meta, bulk + desktop._ref(109))
        with self.assertRaisesRegex(ValueError, 'class'):
            Design(meta.replace(BODY_TRACKING.encode(), b'A'*36), bulk)

    def test_registry_counts_utf16_units(self):
        header = bytes(20)
        encoded = desktop._registry(header, 10, [('Ширина 🛠', 31), ('d2', 54)])
        self.assertEqual(uint(encoded, 20), 3)
        self.assertEqual([reference(encoded, i) for i in (24, 39, 54)], [10, 31, 54])
        self.assertEqual(uint(encoded, 70), 2)
        name, pos = wide(encoded, 74)
        self.assertEqual((uint(encoded, 74), name, reference(encoded, pos)), (9, 'Ширина 🛠', 31))
        self.assertEqual(wide(encoded, pos+11)[0], 'd2')

    def test_document_parameter_preserves_comment_formula_and_flags(self):
        raw = (bytes(22) + pack('<IB', 6, 0) + _wide('Длина 🛠') + pack('<IB', 7, 0)
               + _wide('Depth / 2') + bytes(9) + b'\x01' + _wide('User Parameter')
               + _wide('') + _wide('mm') + _wide('Width') + pack('<dB', .2, 0) + desktop._ref(10))
        pos = raw.index(_wide('Depth / 2')) + len(_wide('Depth / 2'))
        design = Design(*_streams())
        design.primary[100] = raw
        self.assertEqual(desktop._parameter(design, 100, 10, {}), 'Width')
        self.assertEqual(design.primary[100], raw[:pos] + raw[pos+1:])
        design.primary[100] = raw[:pos] + b'\x01' + raw[pos+1:]
        with self.assertRaisesRegex(ValueError, 'flags'):
            desktop._parameter(design, 100, 10, {})

    def test_bad_archive_and_existing_output(self):
        with TemporaryDirectory() as folder:
            source, out = (Path(folder) / name for name in ('raw.f3d', 'result.f3d'))
            source.write_bytes(b'bad archive')
            with self.assertRaises(ValueError):
                desktop.package_history(source, out)
            self.assertFalse(out.exists())
            out.write_bytes(b'keep')
            with self.assertRaises(FileExistsError):
                desktop.package_history(source, out)
            self.assertEqual(out.read_bytes(), b'keep')
            self.assertEqual(source.read_bytes(), b'bad archive')

    def test_insertions_must_be_unique_and_on_the_right_board(self):
        num, ref = asm._integer, asm._ref
        header = [(13, b'history_stream'), *map(num, [4, 4, 0, 1]), *map(ref, [-1, 0, 1, -1])]
        records = [(asm._HISTORY, header)]
        for node, (state, previous, following) in enumerate(((4, -1, 2), (2, 2, -1), (3, 0, 1))):
            fields = [num(state), num(1), num(0), *map(ref, [previous, following, node, -1, 0]), asm._FALSE]
            if state != 2:
                fields.extend((num(1), ref(node), num(2)))
                for slot in (state-2, state):
                    fields.extend((num(1), ref(-1), ref(slot)))
                fields.append(num(0))
            fields.extend((num(0), num(0)))
            records.append(('delta_state', fields))
        records.append((asm._HISTORY_END, []))
        model = [(name, []) for name in ('asmheader', 'body', 'body', 'attr', 'attr')]
        indices = {i: i for i in range(-1, 5)}
        tags, profiles = {3: b'a', 4: b'b'}, [(b'a',), (b'b',)]
        asm._history(bytearray(), records, indices, model, profiles, tags)
        with self.assertRaisesRegex(ValueError, 'disagree'):
            asm._history(bytearray(), records, indices, model, profiles[::-1], tags)
        records[1][1][17] = ref(2)
        with self.assertRaisesRegex(ValueError, 'creation'):
            asm._history(bytearray(), records, indices, model, profiles, tags)


def _example(folder):
    """Three independent cylinders and a fourth, unconsumed offset sketch."""
    import build123d as cad

    shape = cad.Compound([(cad.Pos(x, 0, 2) * cad.Cylinder(2, 4)).solid() for x in (0, 10, 20)])
    cad.export_brep(shape, folder / 'solids.brep')
    _convert(folder, 'solids.brep', 'solids.cadir', False)
    document = json.loads((folder / 'solids.cadir').read_text('utf8'))
    document.pop('source', None)
    document['native'] = {}
    _base_feature(document, 3)
    design = document['design']
    design['features'] = []
    members = []
    options = dict(native_options={}, source_settings={})
    depth = 'test:design:parameter#Depth'
    design['parameters'] = [dict(
        id=depth, name='Depth', scope=design['scopes'][0]['definition'],
        kind=dict(kind='quantity', value=dict(length=1, mass=0, angle=0, time=0)),
        unit=[dict(symbol='mm', power=1)],
        definition=dict(kind='expression', value=dict(kind='neutral', value=dict(
            text='4[mm]', refs=[], measures=[]))), value=dict(kind='number', value=4.), **options)]

    def feature(name, kind, value):
        key = f'test:design:feature#{len(members)}'
        members.append(dict(kind='feature', value=key))
        design['features'].append(dict(id=key, name=name, definition=dict(operation=dict(kind=kind, value=value))))
        return key

    for i in range(4):
        sketch = f'test:design:sketch#{i}'
        owner = feature(f'Круг {i}' if i else 'PrismMaterial-022', 'sketch', sketch)
        frame = dict(origin=dict(x=0, y=0, z=2.5 if i == 3 else 0), x_axis=dict(x=1, y=0, z=0),
                     y_axis=dict(x=0, y=1, z=0), z_axis=dict(x=0, y=0, z=1))
        plane = dict(kind='placed', inputs=[], after=[], resolved=frame, resolved_in={})
        design['sketches'].append(dict(id=sketch, owner=owner, plane=plane, solve=dict(status='current'),
                                       loops=[], **options))
        center = dict(u=i*10., v=0.)
        circle = f'test:design:entity#{i}a'
        for key, kind, value, roles in (
                (circle, 'circle', dict(center=center, radius=2.), []),
                (circle+'b', 'point', center, [dict(of=circle, role=dict(kind='center'))])):
            design['sketch_entities'].append(dict(id=key, sketch=sketch, roles=roles, **options,
                definition=dict(kind='free', value=dict(kind=kind, value=value))))
        if i != 3:
            profile = dict(at=dict(kind='input'), picks=dict(kind='named', value=[
                dict(target=dict(kind='sketch', value=sketch))]))
            feature(f'Pad {i}', 'extrude', dict(
                profile=profile, direction=dict(kind='profile_normal'), origin=dict(kind='profile_plane'),
                span=dict(kind='between', start=dict(kind='at_origin'),
                          end=dict(kind='amount', value=dict(kind='parameter', value=depth))),
                output=dict(body=dict(kind='solid'), boolean=dict(kind='new_body')), **options))
    design['containers'][0]['value']['members'] = members
    design['scopes'][0]['current'][0]['at']['value'] = members[-1]
    (folder / 'example.cadir').write_text(json.dumps(document), encoding='utf8')
    _convert(folder, 'example.cadir', 'raw.f3d', False)
    return folder / 'raw.f3d'


@unittest.skipUnless(_executable().is_file(), 'local cadmpeg 0.7.19 is unavailable')
class GeneratedDesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name)
        cls.source = _example(cls.folder)

    def test_multi_body_readback(self):
        target = self.folder / 'desktop.f3d'
        desktop.package_history(self.source, target)
        validate_f3d(target, exported=True)
        kinds = ['planar_sketch', 'extrude']*3 + ['datum_plane', 'planar_sketch']
        names = verify_timeline(target, kinds)
        self.assertEqual(names[::2][:3], ['PrismMaterial-022', 'Круг 1', 'Круг 2'])
        self.assertEqual(names[-1], 'Круг 3')
        with ZipFile(target) as archive:
            bulk = archive.read(container._DESIGN + 'BulkStream.dat')
            self.assertNotIn(container._IDS[2], bulk)
            self.assertEqual(bulk.count(_wide('PrismMaterial-022')), 1)
            # One component material and two body records per solid.
            self.assertEqual(bulk.count(_wide('PrismMaterial-018')), 7)
            asset = container._PROTEIN.search(bulk)
            self.assertIsNotNone(asset)
            self.assertFalse(any('BrowserSegment' in n for n in archive.namelist()))
        _convert(self.folder, target.name, 'decoded.cadir', False)
        result = json.loads((self.folder / 'decoded.cadir').read_text('utf8'))
        self.assertEqual(len(result['geometry']['bodies']), 3)
        self.assertEqual(len(result['design']['sketches']), 4)
        params = result['design']['parameters']
        self.assertEqual(len(params), 8)
        depth, = [p for p in params if p['name'] == 'Depth']
        self.assertEqual(depth['value']['value'], 4.)
        dependent = [p for p in params if p['definition']['value']['value']['refs'] ==
                     [{'target': {'kind': 'parameter', 'value': depth['id']}}]]
        self.assertEqual(len(dependent), 2)

    def test_bad_parameter_placement_profile_and_result_links(self):
        with ZipFile(self.source) as source:
            meta, bulk = (source.read(container._DESIGN + k + 'Stream.dat') for k in ('Meta', 'Bulk'))
        design = Design(meta, bulk)
        for guid, pos in ((desktop._COLLECTION, 46), (desktop._REGISTRY, 20),
                          (desktop._BINDING, 40), (desktop._PLACEMENT, 21),
                          (desktop._PROFILE, 48), (desktop._EXTRUDE, 170),
                          (desktop._EXTRUDE, -15), (desktop._SELECTION, 40)):
            with self.subTest(guid=guid, pos=pos), self.assertRaises(ValueError):
                record = design.primary[design.rows(guid)[0]]
                bad = bytearray(bulk)
                bad[bulk.index(record) + pos % len(record)] ^= 1
                desktop._convert(meta, bytes(bad), container._IDS[2])

    def test_corrupt_sketch_attribute_leaves_no_output(self):
        bad, target = self.folder / 'bad.f3d', self.folder / 'partial.f3d'
        with ZipFile(self.source) as source, ZipFile(bad, 'x') as out:
            for name in source.namelist():
                data = source.read(name)
                if name.endswith('.smb'):
                    at = data.index(b' 0 0 0 1 1')
                    data = data[:at-1] + b'X' + data[at:]
                out.writestr(name, data)
        with self.assertRaisesRegex(ValueError, 'disagree'):
            desktop.package_history(bad, target)
        self.assertFalse(target.exists())


if __name__ == '__main__':
    unittest.main()
