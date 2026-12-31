"""Exercise editable CADIR selections on solved sketches and solid histories."""

from copy import deepcopy
from math import pi
from pathlib import Path
import unittest

import build123d as cad

from UI.model.f3d_import import read_graph
from UI.model.f3d_import_sketch import Sketch, plane_args
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.fusion_f3d import _executable
from UI.model.fusion_read_profiles import read_loft, read_revolve


def _named(kind, value):
    target = dict(kind=kind, value=value)
    return dict(at=dict(kind='input'), picks=dict(kind='named', value=[dict(target=target)]))


def _solid():
    return dict(body=dict(kind='solid'), boolean=dict(kind='new_body'))


class ProfileReaderTest(unittest.TestCase):
    def setUp(self):
        self.features = []
        self.steps = {}
        self.sketches = {}

    def section(self, key, height, axis=False):
        plane = cad.Plane(origin=(0, 0, height))
        support = Feature.create('Plane', 'datum_plane', plane_args(plane))
        curves = [('circle', dict(center=dict(u=x, v=0), radius=1)) for x in (4, 10)]
        if axis:
            curves.append(('line', dict(start=dict(u=2, v=0), end=dict(u=2, v=8))))
        entities, identities, types = [], {}, {}
        for i, (kind, data) in enumerate(curves):
            entity = f'{key}-{i}'
            definition = dict(kind='free', value=dict(kind=kind, value=data))
            entities.append(dict(id=entity, definition=definition, native_ref=entity, construction=kind == 'line'))
            identities[entity] = dict(primary_id=i+1, secondary_id=0, record_index=i)
            types[i] = kind
        sketch = Sketch(plane, plane, entities, [], identities, types, None)
        feature = Feature.create('Section', 'planar_sketch', sketch.arguments(), support.id)
        self.features.extend((support, feature))
        self.steps[key] = feature
        self.sketches['native-' + key] = feature, sketch
        region = dict(outer=[dict(entity=f'{key}-1')], holes=[])
        pick = _named('sketch_region', dict(sketch=key, region=region))
        native = dict(kind='regions', value=dict(sketch=key, regions=[deepcopy(region)]))
        return pick, native

    def turn(self):
        profile, native = self.section('a', 0, axis=True)
        line = dict(origin=dict(x=2, y=0, z=0), direction=dict(x=0, y=-1, z=0))
        operand = dict(role=dict(subject='whole', relation=dict(kind='coincident')), reversed=True,
                       reference=dict(kind='picks', value=_named('sketch_entity', 'a-2')))
        axis = dict(inputs=[operand], after=[], resolved=line, resolved_in={})
        span = dict(kind='between', start=dict(kind='at_origin'),
                    end=dict(kind='amount', value=dict(kind='parameter', value='Spin')))
        value = dict(profile=profile, axis=axis, span=span, output=_solid())
        spec = dict(kind='revolve', operation='new_body', solid=True, angle=pi/2)
        record = dict(kind='Revolve', swept_selection=dict(profile=native, axis=deepcopy(line)),
                      path_feature_construction=spec)
        graph = FeatureGraph(self.features, {'Spin': pi/2})
        return graph, 'Turn', value, record, self.sketches, lambda ref: ref['value'], self.steps

    def test_revolve_follows_axis_and_angle(self):
        turn = read_revolve(*self.turn())
        sketch = self.steps['a']
        self.assertEqual(turn.input_id, sketch.id)
        self.assertEqual(turn.parameters['profile_count'], 2)
        self.assertEqual(turn.parameters['axis_selection']['kind'], 'sketch_curve')
        graph = FeatureGraph([*self.features, turn], {'Spin': pi/2})
        self.assertAlmostEqual(graph.latest_solid.volume, 4*pi*pi)
        self.assertGreater(graph.latest_solid.center().Z, 0)
        graph.set_parameters({'Spin': pi})
        self.assertAlmostEqual(graph.latest_solid.volume, 8*pi*pi)
        args = deepcopy(sketch.parameters)
        for point in args['entities'][-1]['points']:
            args['points'][point][0] = 3
        graph.edit(sketch.id, parameters=args)
        self.assertAlmostEqual(graph.latest_solid.volume, 7*pi*pi)

    def test_two_sided_turn_swaps_limits_for_reversed_line(self):
        args = self.turn()
        args[2]['span']['start'] = dict(kind='amount', value=dict(kind='literal', value=-pi/6))
        spec = args[3]['path_feature_construction']
        spec['second_side'] = dict(angle=-pi/6, symmetric=False)
        turn = read_revolve(*args)
        self.assertAlmostEqual(turn.parameters['angle'], 30)
        graph = FeatureGraph([*self.features, turn], {'Spin': pi/2})
        self.assertAlmostEqual(graph.latest_solid.volume, 8*pi*(pi/2 + pi/6))
        graph.set_parameters({'Spin': pi/3})
        self.assertAlmostEqual(graph.latest_solid.volume, 4*pi*pi)

    def test_revolve_rejects_unresolved_or_stale_references(self):
        args = self.turn()
        value = args[2]
        operand, = value['axis']['inputs']
        axis = operand['reference']['value']['picks']['value'][0]['target']
        profile = value['profile']['picks']['value'][0]['target']['value']
        for item, field, bad in [(axis, 'value', 'missing'), (axis, 'value', 'a-0'),
                                 (operand, 'reversed', False), (profile, 'sketch', 'missing'),
                                 (value['span']['end']['value'], 'value', 'unknown')]:
            with self.subTest(field=field, bad=bad), self.assertRaises(ValueError):
                previous = item[field]
                item[field] = bad
                try:
                    read_revolve(*args)
                finally:
                    item[field] = previous
        self.steps.clear()
        with self.assertRaises(ValueError):
            read_revolve(*args)

    def test_loft_uses_section_order_and_live_sketch_planes(self):
        sections, groups = [], []
        for key, height in [('a', 0), ('b', 4), ('c', 10)]:
            pick, selected = self.section(key, height)
            section = dict(form=dict(kind='profile', **pick))
            if key != 'b':
                section['condition'] = dict(kind='free', value={})
            sections.insert(0, section)
            groups.insert(0, dict(selected=selected))
        shape = dict(closed=dict(kind='literal', value=False), merge_tangent_faces=dict(kind='literal', value=False))
        value = dict(sections=sections, shape=shape, guides=[], cross=[], output=_solid())
        spec = dict(kind='loft', operation='new_body', rail_groups=[], section_records=[10, 20, 30],
                    closed_flag=dict(value=0), solid_flag=dict(value=1), merge_flag=dict(value=0))
        record = dict(kind='Loft', group_profiles=groups, path_feature_construction=spec)
        args = FeatureGraph(self.features), 'Blend', value, record, self.sketches, None, self.steps
        loft = read_loft(*args)
        ids = [self.steps[k].id for k in 'cba']
        self.assertEqual([s['sketch_id'] for s in loft.parameters['sections']], ids)
        self.assertTrue(set(ids) <= feature_dependencies(loft))
        self.assertEqual(loft.parameters['loft_tangent_edges'], 'keep')
        graph = FeatureGraph([*self.features, loft])
        self.assertAlmostEqual(graph.latest_solid.volume, 10*pi, places=4)
        graph.edit(self.steps['c'].input_id, parameters=plane_args(cad.Plane(origin=(0, 0, 12))))
        self.assertAlmostEqual(graph.latest_solid.volume, 12*pi, places=4)
        for field, bad in [('guides', [{}]), ('cross', [{}]), ('sections', sections[::-1])]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                read_loft(*args[:2], value | {field: bad}, *args[3:])


_SAMPLES = Path(__file__).resolve().parents[1] / 'build' / 'b81core'


@unittest.skipUnless(_executable().is_file(), 'requires local cadmpeg')
class BinaryProfileTest(unittest.TestCase):
    def test_complete_histories(self):
        for sample, kind, angle in [('disk90', 'revolve', 90), ('offset135', 'revolve', 135),
                                    ('offset-90', 'revolve', -90), ('blend1', 'loft', None),
                                    ('blend3', 'loft', None)]:
            with self.subTest(sample=sample):
                path = _SAMPLES / (sample + 'OK.f3d')
                if not path.is_file():
                    self.skipTest(f'local {path.name} not present')
                graph = read_graph(path.read_bytes())
                step = graph.features[-1]
                self.assertEqual(step.kind, kind)
                self.assertEqual(step.parameters.get('angle'), angle)
                self.assertTrue(graph.latest_solid.is_valid)
                if sample == 'offset135':
                    self.assertEqual(step.parameters['axis_selection']['feature_id'], step.input_id)

    def test_boolean_uses_previous_body(self):
        path = _SAMPLES / 'twoturnsOK.f3d'
        if not path.is_file():
            self.skipTest(f'local {path.name} not present')
        graph = read_graph(path.read_bytes())
        first, cut = [f for f in graph.features if f.kind == 'revolve']
        self.assertEqual(cut.parameters['base_id'], first.id)
        self.assertEqual(cut.parameters['operation'], 'cut')
        self.assertLess(graph.latest_solid.volume, graph.results[first.id].volume)
