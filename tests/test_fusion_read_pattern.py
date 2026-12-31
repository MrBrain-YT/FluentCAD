"""Editable Fusion body and feature patterns from the local binary samples."""

from copy import deepcopy
from dataclasses import replace
import json
from math import pi, tau
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from UI.model.f3d_import import _Parameters, _convert, read_graph
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.fusion_f3d import _executable
from UI.model.fusion_read_pattern import read_pattern


def edited(graph, **updates):
    pattern = graph.features[-1]
    return graph.replacing(replace(pattern, parameters=pattern.parameters | updates))


@unittest.skipUnless(_executable().is_file(), 'requires local cadmpeg')
class FusionReadPatternTest(unittest.TestCase):
    def sample(self, name):
        path = Path(__file__).resolve().parents[1] / 'build' / 'b81core' / (name + 'OK.f3d')
        if not path.is_file():
            self.skipTest(f'local {path.name} not present')
        return path.read_bytes()

    def test_grid_and_row(self):
        for name, nx, ny, dx, dy in [('grid', 2, 3, 10, 8), ('rectangular_pattern', 3, 1, 15, 10)]:
            with self.subTest(name=name):
                graph = read_graph(self.sample(name))
                seed, pattern = graph.features[-2:]
                self.assertEqual((pattern.kind, pattern.input_id), ('rectangular_pattern', seed.id))
                args = pattern.parameters
                self.assertEqual((args['count_x'], args['count_y']), (nx, ny))
                self.assertEqual((args['spacing_x'], args['spacing_y']), (dx, dy))
                self.assertEqual(len(graph.latest_solid.solids()), nx*ny)
                changed = edited(graph, count_x=4, spacing_x=12)
                self.assertEqual(len(changed.latest_solid.solids()), 4*ny)
                self.assertEqual({round(s.center().X, 6) for s in changed.latest_solid.solids()}, {9, 21, 33, 45})

    def test_circular_span_and_partial_turn(self):
        graph = read_graph(self.sample('circular_pattern'))
        pattern = graph.features[-1]
        self.assertEqual(pattern.kind, 'circular_pattern')
        args = pattern.parameters
        self.assertEqual((args['count'], args['axis'], args['angle']), (4, 'Z', 360))
        changed = edited(graph, count=3, angle=-180)
        centers = {(round(s.center().X, 6), round(s.center().Y, 6)) for s in changed.latest_solid.solids()}
        self.assertEqual(centers, {(9, 0), (0, -9), (-9, 0)})

    def test_identical_cuts_track_the_seed_and_its_baseline(self):
        for layout, field, count in [('rectangular', 'count_x', 3), ('circular', 'count', 4)]:
            with self.subTest(layout=layout):
                graph = read_graph(self.sample('fp' + layout))
                seed, pattern = graph.features[-2:]
                args = pattern.parameters
                self.assertEqual((pattern.kind, args['layout'], args[field]), ('feature_pattern', layout, count))
                self.assertEqual((pattern.input_id, args['seed_id']), (seed.id, seed.id))
                self.assertEqual(args['before_id'], seed.parameters['base_id'])
                stock = graph.results[args['before_id']].volume
                removed = stock - graph.results[seed.id].volume
                self.assertGreater(removed, 0)
                self.assertAlmostEqual(graph.latest_solid.volume, stock - count*removed)
                changed = edited(graph, **{field: 2})
                self.assertAlmostEqual(changed.latest_solid.volume, stock - 2*removed)

    def test_combo_repeats_only_the_selected_body(self):
        # Isolate both decoded selections from the earlier variable fillet.
        # Use two distinct solids, with the first creator behind the current input.
        with TemporaryDirectory() as temp:
            doc = json.loads(_convert(self.sample('combo'), Path(temp), 'cadir').read_bytes())
        dimension = _Parameters(doc['design']['parameters'])
        stock = Feature.create('Stock', 'primitive', dict(type='box', dimensions=[4, 3, 2]))
        loft = Feature.create('Other', 'primitive', dict(type='box', dimensions=[1, 2, 3], position=[0, 9, 10]), stock.id)
        graph = FeatureGraph([stock, loft], dimension.expressions)
        steps = {}
        for source in doc['design']['features']:
            kind = source['definition']['operation']['kind']
            if kind in ('extrude', 'loft'):
                steps[source['id']] = stock if kind == 'extrude' else loft
        for record in doc['native']['f3d']['design_parameter_scopes']:
            if record['kind'] not in ('R-Pattern', 'C-Pattern'):
                continue
            source, = [f for f in doc['design']['features'] if f['native_ref'] == record['id']]
            value = source['definition']['operation']['value']
            step = read_pattern(graph, source['name'], value, record, {}, dimension, steps)
            graph = FeatureGraph([*graph.features, step], dimension.expressions)
            steps[source['id']] = step
        grid, ring = graph.features[-2:]
        self.assertEqual(grid.parameters['body_targets'], [f'body:{stock.id}'])
        self.assertEqual(grid.input_id, loft.id)
        self.assertEqual(ring.parameters['body_targets'], [f'body:{loft.id}'])
        self.assertCountEqual([round(s.volume) for s in graph.latest_solid.solids()], [24]*3 + [6]*4)
        self.assertEqual(len(edited(graph, count=3).latest_solid.solids()), 6)

    def body_input(self, name):
        with TemporaryDirectory() as temp:
            doc = json.loads(_convert(self.sample(name), Path(temp), 'cadir').read_bytes())
        source, = [f for f in doc['design']['features'] if f['definition']['operation']['kind'] == 'pattern']
        record, = [r for r in doc['native']['f3d']['design_parameter_scopes'] if r['id'] == source['native_ref']]
        value = source['definition']['operation']['value']
        pick, = value['seeds']['bodies']['picks']['value']
        seed = Feature.create('Block', 'primitive', dict(type='box', dimensions=[2, 2, 3], position=[9, 0, 0]))
        steps = {pick['target']['value']['within']['value']: seed}
        params = {p['id']: p['value']['value'] for p in doc['design']['parameters']}
        return value, record, seed, steps, params

    def test_linked_angular_span_is_in_radians_and_axis_must_match(self):
        value, record, seed, steps, params = self.body_input('circular_pattern')
        graph = FeatureGraph([seed], {'Turn': tau})
        spec = value['layout']['value']
        params[spec['angular']['spacing']['value']['span']['value']] = 'Turn'

        def read():
            return read_pattern(graph, 'Ring', value, record, {}, lambda ref: params[ref['value']], steps)

        pattern = read()
        changed = FeatureGraph([seed, pattern], {'Turn': pi})
        self.assertAlmostEqual(changed.latest_solid.solids()[-1].center().X, -graph.latest_solid.center().X)
        spec['axis']['resolved']['origin']['x'] = 1
        with self.assertRaises(ValueError):
            read()

    def test_linked_dimensions_and_unresolved_inputs(self):
        value, record, seed, steps, params = self.body_input('grid')
        graph = FeatureGraph([seed], {'N': 2, 'Gap': 10})
        first = value['layout']['value']['first']['run']['spacing']['value']
        params[first['count']['value']] = 'N'
        params[first['pitch']['value']] = 'Gap'

        def read(spec, inputs):
            return read_pattern(graph, 'Grid', spec, record, {}, lambda ref: params[ref['value']], inputs)

        pattern = read(value, steps)
        changed = FeatureGraph([seed, pattern], {'N': 4, 'Gap': 12})
        self.assertEqual(len(changed.latest_solid.solids()), 12)
        self.assertAlmostEqual(changed.latest_solid.bounding_box().size.X, 38)
        with self.assertRaises(ValueError):
            read(value, {})
        for side in ('first', 'second'):
            with self.subTest(side=side), self.assertRaises(ValueError):
                bad = deepcopy(value)
                direction = bad['layout']['value'][side]['direction']
                direction['inputs'][0]['reference']['value']['picks'] = {'kind': 'unread'}
                read(bad, steps)
        with self.assertRaises(ValueError):
            read(value | {'instances': {'kind': 'implicit', 'value': [1]}}, steps)
        del params[first['pitch']['value']]
        with self.assertRaises(ValueError):
            read(value, steps)
