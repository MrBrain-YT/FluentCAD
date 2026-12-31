"""Local ZIP safety and synthetic Autodesk design graphs. No Fusion account required."""

from io import BytesIO
import json
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

from UI.model import f3z_import
from UI.model.component_graph import component_occurrence_projection
from UI.model.f3d_history_writer import export_history_f3d
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_f3d import _executable


def archive(entries):
    stream = BytesIO()
    with ZipFile(stream, 'w', ZIP_DEFLATED) as result:
        for name, value in entries.items():
            result.writestr(name, value if isinstance(value, bytes) else json.dumps(value))
    return stream.getvalue()


def document(**entries):
    return archive({'Manifest.dat': b'fixture', **entries})


def package(files, root, refs):
    objects = [dict(id=i, relativePath=name, contentType='f3d', references=refs if name == root else [])
               for i, name in enumerate(files)]
    design = dict(rootIds=[list(files).index(root)], designObjects=objects)
    return {**files, 'Manifest.json': {'root': root},
            'DesignDescription.json': {'name': 'Autodesk Design Description', 'version': '0.1',
                                       'designDescription': {'designGraphs': [design]}}}


class ContainerTest(unittest.TestCase):
    def test_without_root_only_individual_parts_are_available(self):
        files = {'B/Втулка.F3D': document(), 'A/Втулка.f3d': document(other=b'other')}
        data = archive({**files, 'cover.png': b'preview'})
        self.assertEqual(f3z_import.parts(data), list(files.items()))
        reader = Mock()
        with self.assertRaisesRegex(ValueError, 'root'):
            f3z_import.read_graph(data, reader)
        reader.assert_not_called()

    def test_explicit_single_document(self):
        raw = document()
        data = archive(package({'a.f3d': raw}, 'a.f3d', []))
        reader = Mock(return_value=FeatureGraph())
        self.assertIs(f3z_import.read_graph(data, reader), reader.return_value)
        reader.assert_called_once_with(raw)

    def test_invalid_or_forged_members(self):
        for data in (b'not ZIP', archive({'foo': b''}), archive({'part.f3d': b'not a zip'}),
                     archive({'part.f3d': archive({'other': b'data'})}), archive({'part.f3d': document()})[:-2]):
            with self.assertRaises(ValueError):
                f3z_import.parts(data)
        mismatched = document(**{'file.bin': b'payload'}).replace(b'file.bin', b'../x.bin', 1)
        with self.assertRaisesRegex(ValueError, 'local header'):
            f3z_import.parts(archive({'part.f3d': mismatched}))

    def test_invalid_transforms_are_never_corrected(self):
        from UI.model.f3z_import_assembly import _motion

        for first in ([0, 0, 0, 0], [-1, 0, 0, 1], [2, 0, 0, 0], [1, 0, 0, float('nan')]):
            with self.assertRaises(ValueError):
                _motion([first, [0, 1, 0, 0], [0, 0, 1, 0]])

    def test_boolean_in_the_next_part_cannot_cut_an_earlier_part(self):
        from UI.model.f3z_import_assembly import _append_part

        def history(hole):
            plane = Feature.create('Plane', 'datum_plane', dict(normal=[0, 0, 1]))

            def profile(radius):
                circle = dict(type='circle', center=[0, 0], radius=radius)
                return Feature.create('Sketch', 'planar_sketch', dict(entities=[circle]), plane.id)

            outer, bore = profile(10), profile(hole)
            pad = Feature.create('Pad', 'extrude', dict(distance=4), outer.id)
            cut = Feature.create('Cut', 'extrude', dict(distance=4, operation='cut', base_id=pad.id), bore.id)
            return FeatureGraph([plane, outer, pad, bore, cut])

        small, large = history(2), history(5)
        graph, _, _ = _append_part(FeatureGraph(), small, 'Small', 1)
        graph, _, _ = _append_part(graph, large, 'Large', 1)
        self.assertFalse(graph.blocked)
        first, second = graph.latest_solid.solids()
        self.assertAlmostEqual(first.volume, small.latest_solid.volume)
        self.assertAlmostEqual(second.volume, large.latest_solid.volume)

    def test_paths_including_ignored_and_nested_members(self):
        link = ZipInfo('link')
        link.external_attr = 0o120777 << 16
        for name in ('../file', '/file', 'C:file', 'folder/../x', 'folder//x', 'x\\..\\file',
                     './hidden', 'x./name', 'file:ads', 'nul.txt', link):
            for data in (archive({name: b'x', 'ok.f3d': document()}),
                         archive({'ok.f3d': archive({'Manifest.dat': b'm', name: b'x'})})):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    f3z_import.parts(data)

    def test_ambiguous_entries_and_metadata(self):
        for data in (archive({'a.f3d': document(), 'A.F3D': document()}),
                     archive({'a.f3d': document(**{'MANIFEST.dat': b'conflict'})}),
                     archive({'ä.f3d': document(), 'a\u0308.f3d': document()})):
            with self.assertRaisesRegex(ValueError, 'Duplicate'):
                f3z_import.parts(data)
        with self.assertRaisesRegex(ValueError, 'duplicate'):
            f3z_import.read_graph(archive({'a.f3d': document(), 'Manifest.json':
                                           b'{"root":"a.f3d","root":"a.f3d"}'}), Mock())

    def test_budgets_before_inflating(self):
        with patch.object(f3z_import, '_MAX_EXPANDED', 4096):
            for files in ({'outer.f3d': document(), 'extra': bytes(4097)},
                          {'a.f3d': document(a=bytes(3000)), 'b.f3d': document(b=bytes(3000))}):
                with self.assertRaisesRegex(ValueError, 'too large'):
                    f3z_import.parts(archive(files))
        with patch.object(f3z_import, '_MAX_ENTRIES', 1), self.assertRaisesRegex(ValueError, 'directory'):
            f3z_import.parts(archive({'a.f3d': document(), 'second': b''}))
        with patch.object(f3z_import, '_MAX_BYTES', 8), self.assertRaisesRegex(ValueError, 'too large'):
            f3z_import.parts(archive({'a.f3d': document()}))

    def test_conflicting_root_missing_reference_cycle_and_derive(self):
        files = {'a.f3d': document(), 'b.f3d': document()}
        wrong = package(files, 'b.f3d', [])
        wrong['Manifest.json']['root'] = 'a.f3d'
        for entries in [wrong, *(package(files, 'b.f3d', [dict(type=kind, ids=[i])])
                                 for kind, i in [('XREF', 1), ('XREF', 8), ('DERIVED', 0)])]:
            reader = Mock()
            data = archive(entries)
            with self.assertRaises(ValueError):
                f3z_import.read_graph(data, reader)
            self.assertEqual(f3z_import.parts(data), list(files.items()))
            reader.assert_not_called()


def field(text, wide=False):
    return pack('<I', len(text)) + text.encode('utf-16le' if wide else 'ascii')


def local(index):
    return pack('<BQH', 1, index, 0)


ROLE = 'aaaabbbb-cccc-dddd-eeee-ffff00001111'
SEGMENT = 'FusionDesignSegmentType'
ASSET = 'FusionAssetName[Active]/'
POSE = [0., -1., 0., 2., 1., 0., 0., 3., 0., 0., 1., 4., 0., 0., 0., 1.]


def assembly(leaf, poses, second=None):
    """Fixture with indexed Component placement records in cm, no placement JSON."""
    with ZipFile(BytesIO(leaf)) as source:
        entries = {key: source.read(key) for key in ('Manifest.dat', ASSET + 'Manifest.dat')}
    asset = entries[ASSET + 'Manifest.dat'][38:110].decode('utf-16le')
    entries['Properties.dat'] = field(json.dumps(dict(docstruct=dict(
        type='assembly-design', version='1.0.0', subtype='synthetic', attributes={}))))
    entries['ComponentReferenceData.json'] = {}
    names = ['root', 'part']
    roles = [ROLE]
    files = {'part.f3d': leaf}
    if second is not None:
        names.append('other')
        roles.append('aaaabbbb-cccc-dddd-eeee-ffff00002222')
        files['other.f3d'] = second
    designs = [{'file-version': 1, 'targetFileName': name + '.f3d', 'displayName': name,
                'lineageUrn': 'urn:adsk.wipprod:dm.lineage:' + name,
                'versionUrn': 'urn:adsk.wipprod:fs.file:vf.' + name + '?version=1'}
               for name in names]
    entries['RedirectionsStream.dat'] = {
        'name': 'RedirectionsStream', 'schema-version': 0, 'designs': designs,
        'references': [{'from': 'root.f3d', 'relativePath': path, 'type': 'XREF',
                        'properties': [{key: {'value': role, 'dataType': 'STRING'}}
                                       for key in ('neutronRole', 'neutronData')]}
                       for path, role in zip(files, roles, strict=True)]}
    if poses:
        header = (field(SEGMENT) + bytes(4) + field(asset, True) + pack('<4I', 1234, 8, 20, (2703 << 18) | 64)
                  + field(SEGMENT) + field('Fusion') + bytes(8))
        types = (pack('<I', 1) + field('CE2913AA-CFE0-4F04-9102-24424ED3BCFA') + field('')
                 + pack('<I', 2) + field('Component') + pack('<I', len(poses)))
        bulk, index = b'', b''
        for number, pose in enumerate(poses, 10):
            role = roles[(number - 10) % len(roles)]
            cross = (pack('<BQBI', 1, 100, 1, 0) + field(asset, True) + bytes(1)
                     + field('E03784ED-5E19-4E14-B9F2-3B07017018CD') + field(role, True) + bytes(1))
            types += pack('<Q', number)
            index += pack('<QQ', number, len(bulk))
            bulk += (field('256') + pack('<QIBI', number, 0, 1, 1) + cross
                     + pack('<IBB16dI', 1, 0, 0, *pose, 1) + local(7)
                     + pack('<BII', 2, 1, 42) + local(8) + local(3) + local(6))
        entries[ASSET + SEGMENT + '1/MetaStream.dat'] = (
            header + types + pack('<II', 0, len(poses)) + index + bytes(20))
        entries[ASSET + SEGMENT + '1/BulkStream.dat'] = bulk
    refs = [dict(type='XREF', ids=list(range(len(roles))), relationships=[
        dict(id=i, metadata=dict(neutronRole=role)) for i, role in enumerate(roles)])]
    return package({**files, 'root.f3d': archive(entries)}, 'root.f3d', refs)


@unittest.skipUnless(_executable().is_file(), 'Requires the local project cadmpeg codec')
class PlacementTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        plane = Feature.create('Plane', 'datum_plane', dict(normal=[0, 0, 1]))
        circle = dict(type='circle', center=[5, 0], radius=3)
        sketch = Feature.create('Profile', 'planar_sketch', dict(entities=[circle]), plane.id)
        pad = Feature.create('Pad', 'extrude', dict(distance=4), sketch.id)
        cls.part = FeatureGraph([plane, sketch, pad])
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'part.f3d'
            cls.leaf = export_history_f3d(cls.part.latest_solid, path, graph=cls.part).read_bytes()

    def test_native_positions_and_shared_editable_history(self):
        other = POSE.copy()
        other[3] += 3
        data = archive(assembly(self.leaf, [POSE, other]))
        reader = Mock(return_value=self.part)
        graph = f3z_import.read_graph(data, reader)
        reader.assert_called_once_with(self.leaf)
        self.assertEqual(len(graph.steps_of_kind('component_create')), 1)
        self.assertEqual(len(graph.steps_of_kind('local_component_instance')), 1)
        records, definitions, owners = component_occurrence_projection(graph)
        self.assertEqual((len(records), len(set(definitions.values())), len(set(owners.values()))), (2, 1, 2))
        graph = FeatureGraph.from_data(graph.to_data())
        pad, = graph.steps_of_kind('extrude')
        graph.edit(pad.id, parameters=dict(distance=8))
        self.assertFalse(graph.blocked)
        centers = [tuple(round(x, 6) for x in s.center()) for s in graph.latest_solid.solids()]
        self.assertCountEqual(centers, [(20, 35, 44), (50, 35, 44)])
        self.assertEqual(self.part.steps_of_kind('extrude')[0].parameters['distance'], 4)

    def test_missing_position_is_never_identity(self):
        data = archive(assembly(self.leaf, []))
        reader = Mock()
        with self.assertRaisesRegex(ValueError, 'placement'):
            f3z_import.read_graph(data, reader)
        reader.assert_not_called()
        self.assertEqual(dict(f3z_import.parts(data))['part.f3d'], self.leaf)

    def test_two_distinct_histories_remain_independent(self):
        second = FeatureGraph.from_data(self.part.to_data())
        pad, = second.steps_of_kind('extrude')
        second.edit(pad.id, parameters=dict(distance=10))
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'other.f3d'
            other = export_history_f3d(second.latest_solid, path, graph=second).read_bytes()
        data = archive(assembly(self.leaf, [POSE, [*POSE[:3], 7, *POSE[4:]]], other))
        from UI.model.f3d_import import read_graph as read_part
        graph = f3z_import.read_graph(data, read_part)
        self.assertEqual(len(graph.steps_of_kind('component_create')), 2)
        first, second = graph.steps_of_kind('extrude')
        graph.edit(first.id, parameters={**first.parameters, 'distance': 8})
        self.assertFalse(graph.blocked)
        centers = [tuple(round(x, 6) for x in s.center()) for s in graph.latest_solid.solids()]
        self.assertCountEqual(centers, [(20, 35, 44), (70, 35, 45)])

    def test_conflicting_roles_do_not_place_a_different_document(self):
        entries = assembly(self.leaf, [POSE])
        design = entries['DesignDescription.json']['designDescription']['designGraphs'][0]
        group, = design['designObjects'][1]['references']
        group['relationships'][0]['metadata']['neutronRole'] = 'unknown'
        with self.assertRaisesRegex(ValueError, 'disagree'):
            f3z_import.read_graph(archive(entries), Mock())
