"""Read actual Fusion streams and edit the reconstructed graph without a source sidecar."""

from dataclasses import replace
from io import BytesIO
from math import pi
from pathlib import Path
from struct import pack_into
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from UI.model.f3d_history_writer import export_history_f3d
from UI.model.f3d_import import read_graph
from UI.model.f3d_timeline import _SEGMENT
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_f3d import _executable


_BUILD = Path(__file__).resolve().parents[1] / 'build'


def edited(graph, step, **changes):
    feature = graph.features[step]
    return graph.replacing(replace(feature, parameters=feature.parameters | changes))


class ArchiveTest(unittest.TestCase):
    def test_legacy_design1_streams_require_an_unambiguous_pair(self):
        from UI.model.f3d_import import _archive
        asset = 'FusionAssetName[Active]/'
        for segments in (['Design1/'], ['Design1/', 'FusionDesignSegmentType1/']):
            buffer = BytesIO()
            with ZipFile(buffer, 'w') as archive:
                archive.writestr('Manifest.dat', b'fixture')
                archive.writestr(asset + 'Manifest.dat', b'fixture')
                for segment in segments:
                    for stream in ('Meta', 'Bulk'):
                        archive.writestr(asset + segment + stream + 'Stream.dat', stream.encode())
            if len(segments) == 1:
                self.assertEqual(_archive(buffer.getvalue()), (b'Meta', b'Bulk'))
            else:
                with self.assertRaisesRegex(ValueError, 'one active Fusion Design'):
                    _archive(buffer.getvalue())

    def test_reject_nonarchives_and_truncation(self):
        for data in (b'', b'not a Fusion design', b'PK\x03\x04' + bytes(100)):
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, 'F3D'):
                read_graph(data)

    def test_archive_size_and_local_member_bounds_are_checked_before_decode(self):
        output = BytesIO()
        with ZipFile(output, 'w') as archive:
            archive.writestr('Manifest.dat', b'x')
        raw = output.getvalue()
        for offset, value, reason in ((raw.index(b'PK\x01\x02') + 24, 100_000_000, 'oversized'),
                                      (26, 65535, 'local ZIP header')):
            data = bytearray(raw)
            pack_into('<I', data, offset, value)
            with self.subTest(offset=offset), patch('subprocess.run', side_effect=AssertionError('codec invoked')):
                with self.assertRaisesRegex(ValueError, reason):
                    read_graph(bytes(data))

    def test_bad_entries_are_rejected_before_decoding(self):
        for name in ('../data', 'x/../data', 'manifest.DAT', 'x\\data'):
            with self.subTest(name=name):
                buffer = BytesIO()
                with ZipFile(buffer, 'w') as archive:
                    archive.writestr('Manifest.dat', b'manifest')
                    archive.writestr(name.replace('\\', '/'), b'test')
                # The Windows ZIP writer normalizes backslashes on input.
                data = buffer.getvalue().replace(b'x/data', name.encode())
                with patch('subprocess.run', side_effect=AssertionError('codec invoked')):
                    with self.assertRaisesRegex(ValueError, 'unsafe'):
                        read_graph(data)


@unittest.skipUnless(_executable().is_file(), 'requires local cadmpeg')
class NativeArchiveTest(unittest.TestCase):
    def sample(self, name):
        path = _BUILD / name
        if not path.is_file():
            self.skipTest(f'local {name} not present')
        return path.read_bytes()

    def test_zstandard_fusion_design_imports_named_rectangle_and_extrusion(self):
        graph = read_graph(self.sample('Fusion-native.f3d'))
        base, sketch, pad = graph.features
        self.assertEqual([base.kind, sketch.kind, pad.kind], ['datum_plane', 'planar_sketch', 'extrude'])
        self.assertEqual((sketch.input_id, pad.input_id), (base.id, sketch.id))
        self.assertEqual(len(sketch.parameters['points']), 4)
        self.assertCountEqual([c['kind'] for c in sketch.parameters['constraints']],
                              ['horizontal', 'vertical'] * 2)
        self.assertAlmostEqual(graph.latest_solid.volume, 72000, delta=.01)
        changed = edited(graph, 2, distance=13.)
        self.assertAlmostEqual(changed.latest_solid.volume, 31200, delta=.01)
        points = sketch.parameters['points']
        for xy in points.values():
            if xy[0] > 0:
                xy[0] += 5
        wider = edited(changed, 1, points=points)
        self.assertAlmostEqual(wider.latest_solid.volume, 33800, delta=.01)
        self.assertAlmostEqual(graph.latest_solid.volume, 72000, delta=.01)

    def test_native_split_regions_face_support_and_both_fillet_references(self):
        graph = read_graph(self.sample('333333-Offline.f3d'))
        features = graph.features
        self.assertEqual([f.kind for f in features], ['datum_plane', 'planar_sketch', 'extrude', 'fillet']*2)
        self.assertEqual(features[4].input_id, features[3].id)
        self.assertEqual(features[5].input_id, features[4].id)
        self.assertEqual(features[6].parameters['operation'], 'cut')
        self.assertEqual(len(features[6].parameters['profiles']), 3)
        self.assertEqual(features[6].parameters['base_id'], features[3].id)
        self.assertAlmostEqual(graph.latest_solid.volume, 102.20, delta=.01)
        for index, changes, increase in ((2, dict(distance=4.2), 5.), (3, dict(radius=.4), .05),
                                         (6, dict(distance=-2.75), 1.), (7, dict(radius=.13), .005)):
            with self.subTest(index=index):
                changed = edited(graph, index, **changes)
                self.assertTrue(changed.latest_solid.is_valid)
                self.assertGreater(changed.latest_solid.volume, graph.latest_solid.volume + increase)

    def test_stored_body_does_not_invent_a_hole(self):
        with self.assertRaisesRegex(ValueError, 'Base Feature'):
            read_graph(self.sample('Fusion-A-Hole.f3d'))

    def test_rebuilds_only_the_named_targets_of_the_four_socket_cuts(self):
        from UI.model.extrude_cut_scope import CUT_TARGETS
        graph = read_graph(self.sample('B81-c37f1c7/FluentCAD-Euro-Socket-Demo-B81.f3d'))
        self.assertEqual(len(graph.features), 56)
        self.assertEqual(len(graph.latest_solid.solids()), 15)
        cuts = [step for step in graph.steps_of_kind('extrude') if step.parameters['operation'] == 'cut']
        self.assertEqual(len(cuts), 4)
        for step, expected in zip(cuts, (1, 4, 4, 11), strict=True):
            before = step.parameters['base_id']
            body = graph.body_names[before][expected]
            self.assertEqual(step.parameters[CUT_TARGETS], dict(mode='keep', bodies=[body]))

    def test_combined_named_parameters_and_variable_round_can_be_edited(self):
        graph = read_graph(self.sample('b81core/History-Parameters.f3d'))
        self.assertEqual(len(graph.features), 14)
        self.assertEqual(len(graph.latest_solid.solids()), 8)
        step, = graph.steps_of_kind('fillet')
        args = step.parameters
        group, = [row for row in args['edge_groups'] if 'radius_points' in row]
        station, = group['radius_points']
        self.assertIsInstance(station['position_percent'], str)
        station['radius'] = .75
        changed = graph.replacing(replace(step, parameters=args))
        self.assertFalse(changed.blocked)
        self.assertEqual(len(changed.latest_solid.solids()), 8)
        self.assertNotAlmostEqual(graph.latest_solid.volume, changed.latest_solid.volume, places=5)

    def test_corrupt_design_record(self):
        output = BytesIO()
        with ZipFile(BytesIO(self.sample('333333-Offline.f3d'))) as source, ZipFile(
                output, 'w', compression=ZIP_DEFLATED) as dest:
            for key in source.namelist():
                data = source.read(key)
                if key == _SEGMENT + 'MetaStream.dat':
                    data = data[:len(data)//2]
                dest.writestr(key, data)
        with self.assertRaises(ValueError):
            read_graph(output.getvalue())

    def exported(self, graph):
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'roundtrip.f3d'
            export_history_f3d(graph.latest_solid, path, graph=graph)
            data = path.read_bytes()
        return read_graph(data)

    def test_primitive_profiles_are_dimensioned(self):
        for kind, dims, area in (('box', [12, 8, 6], 96), ('cylinder', [3, 10], 9*pi)):
            with self.subTest(kind=kind):
                graph = self.exported(FeatureGraph([
                    Feature.create('Stock', 'primitive', dict(type=kind, dimensions=dims))]))
                self.assertTrue(graph.features[1].parameters['constraints'])
                self.assertAlmostEqual(edited(graph, 2, distance=15).latest_solid.volume, area*15, places=5)

    def test_named_depth_and_circular_hole_in_profile(self):
        base = Feature.create('Support', 'datum_plane', dict(normal=[0, 0, 1]))
        sketch = Feature.create('Ring', 'planar_sketch', dict(entities=[
            dict(type='circle', center=[4, -1], radius=r) for r in (6, 2)]), base.id)
        pad = Feature.create('Tube', 'extrude', dict(distance='Height + 2'), sketch.id)
        graph = self.exported(FeatureGraph([base, sketch, pad], {'Height': 6}))
        self.assertAlmostEqual(graph.latest_solid.volume, 32*pi*8, places=5)
        changed = FeatureGraph(graph.features, {**graph.parameters, 'Height': 11})
        self.assertAlmostEqual(changed.latest_solid.volume, 32*pi*13, places=5)

    def test_cut_hole_replays_on_stock(self):
        base = Feature.create('Support', 'datum_plane', dict(normal=[0, 0, 1]))
        profile = Feature.create('Stock profile', 'planar_sketch', dict(entities=[
            dict(type='line', points=[[4, 0], [16, 0], [16, 10], [4, 10], [4, 0]])]), base.id)
        pad = Feature.create('Stock', 'extrude', dict(distance='Height'), profile.id)
        tool = Feature.create('Tool', 'planar_sketch', dict(entities=[
            dict(type='circle', center=[8, 5], radius=2)]), base.id)
        cut = Feature.create('Hole', 'extrude', dict(distance=15, base_id=pad.id, operation='cut'), tool.id)
        graph = self.exported(FeatureGraph([base, profile, pad, tool, cut], {'Height': 10}))
        self.assertEqual(graph.features[-1].parameters['operation'], 'cut')
        self.assertAlmostEqual(graph.latest_solid.volume, 1200-40*pi, places=5)
        self.assertAlmostEqual(edited(graph, 4, distance=4).latest_solid.volume, 1200-16*pi, places=5)

    def test_sketch_only_has_no_fabricated_solid(self):
        base = Feature.create('Base', 'datum_plane', dict(normal=[0, 0, 1]))
        sketch = Feature.create('Curves', 'planar_sketch', dict(entities=[
            dict(type='spline', points=[[0, 0], [1, 4], [6, 3], [8, 0]]),
            dict(type='arc', points=[[0, 0], [8, 0], [4, -2]]),
            dict(type='circle', center=[14, 0], radius=2)]), base.id)
        graph = self.exported(FeatureGraph([base, sketch]))
        self.assertIsNone(graph.latest_solid)
        self.assertCountEqual([e['type'] for e in graph.features[-1].parameters['entities']
                               if not e.get('construction')], ['spline', 'arc', 'circle'])

    def test_revolution_and_free_loft(self):
        low = Feature.create('Low', 'datum_plane', dict(normal=[0, 0, 1]))
        high = Feature.create('High', 'datum_plane', dict(normal=[0, 0, 1], origin=[0, 0, 15]))

        def profile(base, x):
            points = [[x, 0], [x+12, 0], [x+12, 10], [x, 10], [x, 0]]
            return Feature.create('Profile', 'planar_sketch', dict(entities=[dict(type='line', points=points)]),
                                  base.id)

        a, b = profile(low, 4), profile(high, 5)
        turn = Feature.create('Turn', 'revolve', dict(axis_direction=[0, 1, 0], angle=135), a.id)
        graph = self.exported(FeatureGraph([low, a, turn]))
        self.assertAlmostEqual(edited(graph, 2, angle=90).latest_solid.volume,
                               graph.latest_solid.volume*2/3, places=5)
        loft = Feature.create('Loft', 'loft', dict(sections=[
            dict(sketch_id=p.id, profile_index=0) for p in (a, b)]))
        graph = self.exported(FeatureGraph([low, a, high, b, loft]))
        self.assertAlmostEqual(edited(graph, 2, origin=[0, 0, 20]).latest_solid.volume, 2400., places=5)


if __name__ == '__main__':
    unittest.main()
