"""Orthographic drawing reconstruction specs on exact native CAD stock."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND, view_bounds
from UI.model.drawing_projected_view import DRAWING_PROJECTED_VIEW_KIND
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


def stock():
    seed = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [20., 12., 8.]})
    graph = FeatureGraph([seed])
    return graph, seed, graph.body_names[seed.id][0]


class RewrittenOrthographicTest(unittest.TestCase):
    def test_base_size_projection_rebuild_and_snapshot(self):
        graph, seed, body = stock()
        base = Feature.create('Front', DRAWING_BASE_VIEW_KIND,
                              {'body_id': body, 'orientation': 'front', 'scale': '1:2'}, seed.id)
        graph = graph.inserting(1, [base])
        right = Feature.create('Right', DRAWING_PROJECTED_VIEW_KIND, {'placement': 'right', 'gap': 12.}, base.id)
        graph = graph.inserting(2, [right])
        self.assertIs(graph.latest_solid, graph.results[seed.id])
        front = graph.results[base.id]
        self.assertAlmostEqual(view_bounds(front)[1] - view_bounds(front)[0], 10.)
        view = graph.results[right.id]
        self.assertIs(view.parent, front)
        self.assertAlmostEqual(view.offset[0] + view_bounds(view.child)[0] - view_bounds(front)[1], 12.)
        duplicate = Feature.create('Duplicate', DRAWING_PROJECTED_VIEW_KIND, right.parameters, base.id)
        with self.assertRaisesRegex(ValueError, 'already has'):
            graph.inserting(3, [duplicate])
        resized = graph.replacing(replace(seed, parameters={**seed.parameters, 'dimensions': [35., 12., 8.]}))
        view = resized.results[base.id]
        self.assertAlmostEqual(view_bounds(view)[1] - view_bounds(view)[0], 17.5)
        with TemporaryDirectory() as location:
            path = Path(location) / 'drawing.fcad'
            save_snapshot(path, resized.latest_solid, [], [], feature_graph=resized)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), resized.to_data())
            self.assertEqual(view_bounds(reopened.results[base.id]), view_bounds(view))
