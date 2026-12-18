"""Small analytic drawing fixture with a parameterized front-view span."""
import unittest

from UI.model.drawing_base_view import DRAWING_BASE_VIEW_KIND, view_bounds
from UI.model.feature_graph import Feature, FeatureGraph


def stock():
    step = Feature.create('Drawing stock', 'primitive', {'type': 'box', 'dimensions': ['span', 12., 8.]})
    graph = FeatureGraph([step], {'span': '20'})
    return graph, step, graph.body_names[step.id][0]


class DrawingBaseViewTest(unittest.TestCase):
    def test_true_span_is_scaled_without_editing_the_source(self):
        graph, source, identity = stock()
        step = Feature.create('Front', DRAWING_BASE_VIEW_KIND,
                              {'body_id': identity, 'orientation': 'front', 'scale': '1:2'}, source.id)
        view = graph.inserting(len(graph.features), [step])
        left, right, _, _ = view_bounds(view.results[step.id])
        self.assertAlmostEqual(right - left, 10.)
        self.assertIs(view.latest_solid, graph.latest_solid)
