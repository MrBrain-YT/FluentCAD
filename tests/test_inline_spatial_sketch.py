"""Embedded 3D sketch curves remain in their parent feature and out of its 2D profiles."""
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.sketch_sweep import build_sketch_sweep, sweep_chain


class InlineSpatialSketchTest(unittest.TestCase):
    def make_graph(self):
        support = Feature.create('Support', 'datum_plane', {'origin': [7, 0, 3]})
        feature = Feature.create('Mixed sketch', 'planar_sketch', {
            'points': {'o': [0, 0]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 1}],
            'inline_spatial_curves': [
                {'id': 'chain', 'kind': 'line', 'points': [[0, 0, 0], [0, 0, 9], [6, 0, 9]]},
                {'id': 'arc', 'kind': 'arc', 'points': [[0, 4, 0], [0, 8, 0], [0, 6, 2]]},
                {'id': 'spline', 'kind': 'fit_spline', 'points': [[4, 0, 1], [6, 4, 2], [8, 1, 5]]},
            ],
        }, support.id)
        return FeatureGraph([support, feature]), support.id, feature.id

    def test_round_trip_support_motion_and_use_as_spatial_sweep_path(self):
        graph, support, feature = self.make_graph()
        graph = FeatureGraph.from_data(graph.to_data())
        sketch = graph.results[feature]
        self.assertEqual(len(sketch.profiles), 1)
        self.assertAlmostEqual(sketch.profiles[0].area, math.pi)
        self.assertEqual(len(sketch.inline_spatial_edges), 4)
        self.assertEqual(len(sketch.tools), 1)
        edges = dict(projectable_sketch_curves(sketch))
        self.assertEqual(tuple(edges['inline3d:chain:0'].position_at(1)), (7., 0., 12.))
        chain = [[feature, 'inline3d:chain:0'], [feature, 'inline3d:chain:1']]
        self.assertAlmostEqual(sum(edge.length for edge in sweep_chain(chain, graph.results)), 15.)
        self.assertAlmostEqual(build_sketch_sweep(sketch.profiles[0], chain, graph.results).volume, 15. * math.pi)
        self.assertAlmostEqual(edges['inline3d:arc:0'].length, 2 * math.pi)
        old_names = tuple(edges)
        graph.edit(support, parameters={'origin': [7, 4, 3]})
        moved = dict(projectable_sketch_curves(graph.results[feature]))
        self.assertEqual(tuple(moved), old_names)
        self.assertEqual(tuple(moved['inline3d:chain:0'].position_at(1)), (7., 4., 12.))

    def test_invalid_spatial_edit_does_not_change_live_graph(self):
        graph, _, feature = self.make_graph()
        original = graph.to_data()
        params = dict(graph.features[-1].parameters, inline_spatial_curves=[
            {'id': 'bad', 'kind': 'line', 'points': [[2, 2, 2], [2, 2, 2]]}])
        with self.assertRaises((ValueError, RebuildError)):
            graph.edit(feature, parameters=params)
        self.assertEqual(graph.to_data(), original)


if __name__ == '__main__':
    unittest.main()
