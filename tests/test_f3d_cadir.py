"""Exercise source-less CADIR history generation with the pinned local CLI."""

from copy import deepcopy
import csv
from io import StringIO
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import build123d as cad

from UI.model.f3d_cadir import write_cadir
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_f3d import _executable
from UI.model.fusion_history import history_plan


def plane(name='Plane', normal=(0, 0, 1), **kwargs):
    return Feature.create(name, 'datum_plane', dict(normal=list(normal), **kwargs))


def sketch(base, entities, name='Эскиз', **kwargs):
    return Feature.create(name, 'planar_sketch', dict(entities=entities, **kwargs), base.id)


def pad(profile, distance, name='Толщина', **kwargs):
    return Feature.create(name, 'extrude', dict(distance=distance, **kwargs), profile.id)


def circle(center, radius):
    return dict(type='circle', center=center, radius=radius)


def line(*points):
    return dict(type='line', points=list(points))


def outline(x):
    return line([x, 0], [x + 12, 0], [x + 12, 10], [x, 10], [x, 0])


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def operations(document):
    design = document['design']
    features = {f['id']: f['definition']['operation'] for f in design['features']}
    return [features[m['value']] for container in design['containers']
            for m in container['value']['members'] if m['kind'] == 'feature']


def region(operation):
    target, = operation['value']['profile']['picks']['value']
    return target['target']['value']['region']


class _CadirCase(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def write(self, graph):
        plan = history_plan(graph)
        previous = deepcopy(plan)
        path = write_cadir(graph, plan, [f.name for f in graph.features], self.folder)
        self.assertEqual(previous, plan)
        self.assertEqual(path.parent, self.folder)
        self.assertEqual(path.suffix, '.cadir')
        self.assertEqual(list(self.folder.iterdir()), [path])
        return path


class CadirTest(_CadirCase):
    def reject(self, graph, reason):
        with patch('subprocess.run', side_effect=AssertionError('unexpected conversion')):
            with self.assertRaisesRegex(ValueError, reason):
                self.write(graph)
        self.assertFalse(list(self.folder.iterdir()))

    def test_refuse_lost_steps_and_sketch_content_before_conversion(self):
        base = plane()
        profile = sketch(base, [outline(0)])
        self.reject(FeatureGraph([base, profile]), 'without solid')
        offset = plane(origin=[0, 0, 5])
        lifted = sketch(offset, [circle([1, 2], 3)])
        self.reject(FeatureGraph([offset, lifted, pad(lifted, 3)]), 'offset')
        tilted = plane(normal=(1, 1, 1))
        oblique = sketch(tilted, [circle([0, 0], 4)])
        self.reject(FeatureGraph([tilted, oblique, pad(oblique, 3)]), 'parallel')
        bezier = sketch(base, [dict(type='spline', points=[[0, 0], [1, 1], [4, 3], [4, 0]])])
        self.reject(FeatureGraph([base, bezier]), 'spline')
        cut = sketch(base, [circle([6, 5], 2)], 'Hole')
        body = pad(profile, 5)
        tool = pad(cut, 5, 'Cut', base_id=body.id, operation='cut')
        self.reject(FeatureGraph([base, profile, body, cut, tool]), 'cut on an existing body')

    def test_refuse_ambiguous_partial_curves(self):
        base = plane()
        profile = sketch(base, [outline(0), line([4, -1], [4, 11])])
        self.reject(FeatureGraph([base, profile, pad(profile, 4)]), 'split')

    def test_refuse_unmatched_names_and_unlinked_planes(self):
        first, second = plane(), plane('Unused')
        profile = sketch(first, [circle([0, 0], 2)])
        graph = FeatureGraph([first, second, profile, pad(profile, 4)])
        self.reject(graph, 'unused construction')
        with self.assertRaisesRegex(ValueError, 'unique names'):
            write_cadir(graph, history_plan(graph), ['X'] * 4, self.folder)

    def test_refuse_stale_parameter_evaluation(self):
        base = plane()
        profile = sketch(base, [outline(0)])
        graph = FeatureGraph([base, profile, pad(profile, 'Depth')], {'Depth': 4})
        plan = history_plan(graph)
        plan['parameters']['Depth'] = 5
        with self.assertRaisesRegex(ValueError, 'matching rebuilt'):
            write_cadir(graph, plan, ['A', 'B', 'C'], self.folder)
        self.assertFalse(list(self.folder.iterdir()))


@unittest.skipUnless(_executable().is_file(), 'local cadmpeg 0.7.19 is not installed')
class CadirIntegrationTest(_CadirCase):
    def cli(self, *args):
        process = subprocess.run([_executable(), *args], cwd=self.folder, capture_output=True,
                                 timeout=120, encoding='utf-8',
                                 creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        return process.stdout

    def convert(self, graph):
        path = self.write(graph)
        source = read(path)
        self.assertEqual(source['ir_version'], '11')
        self.assertNotIn('source', source)
        self.assertFalse(source['native'])
        self.cli('convert', path.name, '-o', 'output.f3d', '--no-salvage', '--report', 'report.json')
        report = read(self.folder / 'report.json')
        self.assertFalse(report['check_report']['findings'])
        self.assertFalse((report.get('decode_report') or {}).get('losses'))
        self.assertEqual(report['export']['write_path']['kind'], 'synthesized')
        lowering = report['export']['lowering']
        self.assertFalse(lowering['freeze_boundaries'])
        self.assertEqual([f['outcome'] for f in lowering['features']], ['editable'] * len(operations(source)))
        self.cli('check', 'output.f3d')
        self.cli('diff', '--geometry', path.name, 'output.f3d')
        self.cli('dump', 'output.f3d', '-o', 'read.json')
        self.result = read(self.folder / 'read.json')
        for field in ('sketches', 'sketch_entities', 'sketch_constraints'):
            self.assertEqual(len(source['design'][field]), len(self.result['design'][field]), field)
        self.assertEqual([b['kind'] for b in self.result['geometry']['bodies']],
                         ['solid'] * len(graph.latest_solid.solids()))
        self.features, self.params = [
            list(csv.DictReader(StringIO(self.cli('query', query, 'output.f3d')), delimiter='\t'))
            for query in ('features', 'params')]
        self.assertTrue(all(f['rolled_back'] == f['suppressed'] == 'no' for f in self.features))
        self.assertTrue(all(f['status'] == 'current' for f in self.features if f['operation'] == 'extrude'))
        return source

    def test_local_solid_view_with_world_space_profile_wires(self):
        base = plane(origin=[0, 0, 7])
        profile = sketch(base, [outline(0), circle([5, 5], 2)])
        graph = FeatureGraph([base, profile, pad(profile, 6)])
        plan = history_plan(graph)
        plan['steps'][0]['frame']['origin'][2] = 0
        view = SimpleNamespace(features=graph.features, parameters=graph.parameters, results=graph.results,
                               latest_solid=graph.latest_solid.moved(cad.Location((0, 0, -7))))
        path = write_cadir(view, plan, ['Support', 'Profile', 'Body'], self.folder)
        self.assertEqual(len(region(operations(read(path))[-1])['holes']), 1)

    def test_arc_slot_with_polygon_and_circle_holes_and_reversed_normal(self):
        base = plane(normal=(0, -1, 0), origin=[2, 0, 5])
        profile = sketch(base, [
            line([0, 0], [14, 0]), dict(type='arc', points=[[14, 0], [14, 8], [18, 4]]),
            line([14, 8], [0, 8]), dict(type='arc', points=[[0, 0], [0, 8], [-4, 4]]),
            line([2, 2], [6, 2], [4, 6], [2, 2]), circle([11, 4], 1.5)])
        source = self.convert(FeatureGraph([base, profile, pad(profile, 3.25)]))
        self.assertEqual([f['operation'] for f in self.features], ['sketch', 'extrude'])
        self.assertEqual(self.features[0]['name'], 'Эскиз')
        self.assertTrue(operations(source)[1]['value']['direction']['reversed']['value'])
        for doc in (source, self.result):
            selected = region(operations(doc)[1])
            self.assertEqual(len(selected['outer']), 4)
            self.assertEqual(sorted(len(h) for h in selected['holes']), [1, 3])
        self.assertEqual(float(self.params[0]['value']), -3.25)

    def test_split_disjoint_profiles_preserve_one_sketch_and_one_driving_depth(self):
        base = plane()
        profile = sketch(base, [outline(0), outline(21)])
        body = pad(profile, 5.5, profiles=[dict(profile_index=1), dict(profile_index=0)])
        source = self.convert(FeatureGraph([base, profile, body]))
        self.assertEqual([f['operation'] for f in self.features], ['sketch', 'extrude', 'extrude'])
        _, left, right = operations(source)
        self.assertEqual(left['value']['span'], right['value']['span'])
        a, b = [{e['entity'] for e in region(op)['outer']} for op in (left, right)]
        self.assertEqual((len(a), len(b), len(a & b)), (4, 4, 0))
        lengths = [p for p in self.params if p['unit'] == 'mm']
        self.assertEqual(lengths[1]['expression'], lengths[0]['name'])

    def test_ring_and_disk_of_one_sketch_use_different_profiles(self):
        base = plane()
        profile = sketch(base, [circle('c', 'Inner'), circle('c', 8)], points={'c': [0, 0]})
        first = pad(profile, 'Depth', profile_index=0)
        second = pad(profile, '-(Depth + 1)', 'Back', base_id=first.id, profile_index=1)
        self.convert(FeatureGraph([base, profile, first, second], {'Inner': 3, 'Depth': 'Inner * 2'}))
        profiles = [region(op) for op in operations(self.result) if op['kind'] == 'extrude']
        self.assertEqual(sorted(len(r['holes']) for r in profiles), [0, 1])
        self.assertEqual([float(p['value']) for p in self.params if p['owner'].startswith('Extrude')
                          and p['unit'] == 'mm'], [6, -7])
        self.assertIn('Inner * 2', [p['expression'] for p in self.params])
        self.assertIn('Depth + 1[mm]', [p['expression'] for p in self.params])

    def test_long_timeline_all_principal_planes_and_offset_reference_sketch(self):
        features = []
        previous = None
        for n in range(12):
            axis = [0, 0, 0]
            axis[n % 3] = 1 if n % 2 else -1
            base = plane(f'Plane {n}', normal=axis)
            profile = sketch(base, [circle([20*n + 8, 3], 2)], f'Profile {n}')
            body = pad(profile, 'Depth' if n % 2 else '-Depth', f'Body {n}', base_id=previous)
            features.extend((base, profile, body))
            previous = body.id
        support = plane('Offset', origin=[0, 0, -7])
        features.extend((support, sketch(support, [line([1, 1], [2, 3])], 'Reference')))
        self.convert(FeatureGraph(features, {'Depth': '0.4 cm'}))
        self.assertEqual([f['operation'] for f in self.features],
                         ['sketch', 'extrude'] * 12 + ['datum', 'sketch'])
        self.assertEqual([p['expression'] for p in self.params].count('Depth'), 11)
        self.assertEqual(len(self.result['geometry']['bodies']), 12)

    def test_rebuilt_constraints_and_parameterized_coordinates(self):
        base = plane()
        profile = sketch(base, [line('a', 'b', 'c', 'd', 'a'), circle('e', 'Radius')],
                         points=dict(a=[0, 0], b=[9, 0], c=[12, 10], d=[0, 10], e=['X0', 4]),
                         constraints=[dict(kind='fixed', entities=['a'], value=[0, 0]),
                                      dict(kind='horizontal', entities=[['a', 'b']]),
                                      dict(kind='vertical', entities=[['d', 'a']]),
                                      dict(kind='parallel', entities=[['a', 'b'], ['c', 'd']]),
                                      dict(kind='distance', entities=['a', 'b'], value='Width')])
        self.convert(FeatureGraph([base, profile, pad(profile, 3)], {'Width': 9, 'X0': 4, 'Radius': 1.5}))
        written = {c['relation']['kind'] for c in self.result['design']['sketch_constraints']}
        self.assertTrue({'distance', 'horizontal', 'vertical', 'parallel', 'radial'} <= written)
        self.assertTrue({'Width', 'X0', 'Radius'} <= {p['name'] for p in self.params})

    def test_rotated_rectangle_with_parameterized_width(self):
        base = plane(x_dir=[1, 1, 0], origin=[3, 5, 0])
        profile = Feature.create('Rotated', 'rectangle_sketch', dict(width='Width', height=6), base.id)
        self.convert(FeatureGraph([base, profile, pad(profile, 3)], {'Width': 12}))
        self.assertEqual(len(self.result['design']['sketch_constraints']), 8)
        self.assertIn('Width', [p['name'] for p in self.params])

    def test_horizontal_constraint_on_custom_yz_axes_survives_as_vertical(self):
        base = plane(normal=(1, 0, 0), x_dir=[0, 0, 1])
        profile = sketch(base, [line('a', 'b', 'c', 'a')], points=dict(a=[0, 0], b=[6, 0], c=[5, 5]),
                         constraints=[dict(kind='horizontal', entities=[['a', 'b']])])
        source = self.convert(FeatureGraph([base, profile, pad(profile, 5)]))
        for doc in (source, self.result):
            relation, = doc['design']['sketch_constraints']
            self.assertEqual(relation['relation']['kind'], 'vertical')

    def test_reject_writer_omission_even_when_output_is_editable(self):
        base = plane(x_dir=[1, 1, 0])
        profile = sketch(base, [line('a', 'b', 'c', 'a')], points=dict(a=[0, 0], b=[6, 0], c=[5, 5]),
                         constraints=[dict(kind='horizontal', entities=[['a', 'b']])])
        with self.assertRaisesRegex(ValueError, 'writer.sketch-content-omitted'):
            self.write(FeatureGraph([base, profile, pad(profile, 5)]))
        self.assertFalse(list(self.folder.iterdir()))

    def test_shared_endpoints_and_arc_through_point(self):
        base = plane()
        profile = sketch(base, [line('a', 'b'), dict(type='arc', points=['c', 'a', 't'])],
                         points=dict(a=[0, 0], b=[10, 0], c=[10, 0], t=[5, 'Rise']),
                         constraints=[dict(kind='coincident', entities=['c', 'b']),
                                      dict(kind='fixed_curve', entities=[['a', 'b']],
                                           value=[[0, 0], [10, 0]])])
        source = self.convert(FeatureGraph([base, profile, pad(profile, -2)], {'Rise': 4}))
        vertices = [entity for entity in source['design']['sketch_entities'] if entity['roles']]
        self.assertEqual(sorted(len(v['roles']) for v in vertices), [1, 2, 2])
        self.assertIn('Rise', [p['name'] for p in self.params])
        self.assertIn('coincident', [c['relation']['kind'] for c in self.result['design']['sketch_constraints']])

    def test_primitives_with_principal_caps(self):
        box = Feature.create('Box', 'primitive', dict(type='box', dimensions=[4, 6, 12], position=[2, 2, 3]))
        cylinder = Feature.create('Cylinder', 'primitive',
                                  dict(type='cylinder', dimensions=[4, 6], position=[24, 2, -3]), box.id)
        self.convert(FeatureGraph([box, cylinder]))
        self.assertEqual([f['operation'] for f in self.features], ['sketch', 'extrude'] * 2)
