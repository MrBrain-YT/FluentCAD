"""Final archive checks using synthetic designs without any source F3D."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from test_f3d_cadir import circle, line, outline, pad, plane, sketch
from UI.model.f3d_history_writer import export_history_f3d
from UI.model.f3d_timeline import verify_timeline
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_f3d import _convert, _executable


@unittest.skipUnless(_executable().is_file(), 'prepare the bundled cadmpeg codec')
class OfflineArchiveTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.path = self.root / 'Проверка.f3d'

    def export(self, graph):
        export_history_f3d(graph.latest_solid, self.path, graph=graph)
        with ZipFile(self.path) as archive:
            self.assertIsNone(archive.testzip())
            self.assertFalse(any(key.endswith(('.py', '.fcad', '.cadir', '.json')) for key in archive.namelist()))
        check = self.path.with_suffix('.cadir')
        _convert(self.root, self.path.name, check.name, False)
        return json.loads(check.read_text(encoding='utf-8'))['design']

    def test_displaced_sketch_with_hole_keeps_local_and_world_frames(self):
        support = plane('XZ', normal=(0, 1, 0), origin=[2, 3, 7])
        profile = sketch(support, [outline(0), circle([5, 5], 2)])
        history = FeatureGraph([support, profile, pad(profile, -6)])
        result = self.export(history)
        self.assertEqual(verify_timeline(self.path, [f.kind for f in history.features]),
                         [f.name for f in history.features])
        frame = result['sketches'][0]['plane']['resolved']
        self.assertEqual(frame['origin'], dict(x=0, y=3, z=0))
        self.assertEqual(frame['x_axis'], dict(x=1, y=0, z=0))
        self.assertEqual(frame['y_axis'], dict(x=0, y=0, z=-1))
        self.assertIn(-6, [p['value']['value'] for p in result['parameters']])

    def test_planes_keep_creation_order_when_used_in_reverse(self):
        first = plane('A', origin=[0, 0, 7])
        second = plane('B', origin=[0, 0, -4])
        a = sketch(second, [outline(0)], name='P')
        b = sketch(first, [circle([30, 2], 2)], name='Q')
        start = pad(a, 2, 'S')
        graph = FeatureGraph([first, second, a, start, b, pad(b, 3, 'T', base_id=start.id)])
        result = self.export(graph)
        self.assertEqual(verify_timeline(self.path, [f.kind for f in graph.features]),
                         [f.name for f in graph.features])
        self.assertEqual([s['plane']['resolved']['origin']['z'] for s in result['sketches']], [-4, 7])

    def test_independent_sketch_keeps_its_offset_and_local_basis(self):
        support = plane('XZ', normal=(0, 1, 0), origin=[2, 4, 5], x_dir=[1, 0, 0])
        profile = sketch(support, [circle([2, 4], 1)])
        result = self.export(FeatureGraph([support, profile]))
        frame = result['sketches'][0]['plane']['resolved']
        self.assertEqual(frame['origin'], dict(x=0, y=4, z=0))
        self.assertEqual(frame['x_axis'], dict(x=1, y=0, z=0))
        self.assertEqual(frame['y_axis'], dict(x=0, y=0, z=-1))
        curve, = [e['definition']['value']['value'] for e in result['sketch_entities']
                  if e['definition']['value']['kind'] == 'circle']
        self.assertEqual(curve['center'], dict(u=4, v=-1))

    def test_named_dimension_drives_two_independent_bodies_on_same_plane(self):
        support = plane(origin=[0, 0, 8])
        a = sketch(support, [circle([4, 3], 2)], name='Disk')
        b = sketch(support, [line([17, 0], [30, 0], [23, 8], [17, 0])], name='Triangle')
        first = pad(a, 'Wall')
        second = pad(b, '-(Wall + 1)', name='Back', base_id=first.id)
        graph = FeatureGraph([support, a, first, b, second], {'Wall': 3})
        result = self.export(graph)
        self.assertEqual(verify_timeline(self.path, [f.kind for f in graph.features]),
                         [f.name for f in graph.features])
        self.assertEqual(len(result['sketches']), 2)
        for profile in result['sketches']:
            self.assertEqual(profile['plane']['resolved']['origin']['z'], 8)
        wall, = [p for p in result['parameters'] if p['name'] == 'Wall']
        depth, = [p for p in result['parameters'] if p['name'] == 'FcValue1']
        formula = depth['definition']['value']['value']
        self.assertEqual(formula['refs'][0]['target']['value'], wall['id'])
        self.assertEqual(formula['text'], '$0 + 1[mm]')

    def test_numeric_value_cannot_replace_a_driving_expression(self):
        from copy import deepcopy
        from UI.model.f3d_compile import _verify_design
        support = plane()
        profile = sketch(support, [circle([2, 1], 3)])
        graph = FeatureGraph([support, profile, pad(profile, 'Width + 2')], {'Width': 7})
        original = self.export(graph)
        changed = deepcopy(original)
        depth, = [p for p in changed['parameters'] if p['name'] == 'FcValue1']
        depth['definition']['value']['value'].update(refs=[], text='9[mm]')
        with self.assertRaisesRegex(ValueError, 'expression dependencies'):
            _verify_design(original, changed)

    def test_centered_cylinder_compiles_to_editable_profile_and_extrusion(self):
        feature = Feature.create('Бобышка', 'primitive', dict(type='cylinder', dimensions=[3, 10]))
        result = self.export(FeatureGraph([feature]))
        labels = verify_timeline(self.path, ['datum_plane', 'planar_sketch', 'extrude'])
        self.assertEqual(labels[-1], feature.name)
        self.assertEqual(result['sketches'][0]['plane']['resolved']['origin']['z'], -5)

    def test_standalone_cubic_and_arc_keep_control_points(self):
        support = plane()
        profile = sketch(support, [
            dict(type='spline', points=[[0, 0], [1, 4], [6, 3], [8, 0]]),
            dict(type='arc', points=[[0, 0], [8, 0], [4, -2]]),
            circle([14, 0], 2)])
        result = self.export(FeatureGraph([support, profile]))
        curves = [e['definition']['value'] for e in result['sketch_entities']]
        spline, = [c['value'] for c in curves if c['kind'] == 'nurbs']
        self.assertEqual(spline['degree'], 3)
        self.assertEqual(spline['poles']['points'][1], dict(point=dict(u=1, v=4), weight=1))
        self.assertTrue({'arc', 'circle'} <= {c['kind'] for c in curves})

    def test_failed_readback_does_not_replace_destination(self):
        support = plane()
        profile = sketch(support, [circle([0, 0], 2)])
        graph = FeatureGraph([support, profile, pad(profile, 5)])
        self.path.write_bytes(b'preserve this file')
        with patch('UI.model.f3d_compile._check_bodies', side_effect=ValueError('bad geometry')):
            with self.assertRaisesRegex(ValueError, 'bad geometry'):
                self.export(graph)
        self.assertEqual(self.path.read_bytes(), b'preserve this file')
        self.assertEqual(list(self.root.iterdir()), [self.path])
