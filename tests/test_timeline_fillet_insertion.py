"""Conservative topology rebasing for Fillet at Marker."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.timeline_fillet import fillet_at_boundary, insert_timeline_fillet


class TimelineFilletInsertionTest(unittest.TestCase):
    def stock(self):
        body = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 12, 14]})
        move = Feature.create('Later Move', 'move', {'translation': [4, 0, 0]}, body.id)
        return body, move, FeatureGraph([body, move])

    def test_rounding_changes_geometry_and_rebuilds_later_move_and_exact_face(self):
        body, move, graph = self.stock()
        original = graph.results[body.id]
        _, prefix = fillet_at_boundary(graph, 1, 0, 1.)
        survivor = next(i for i, face in enumerate(original.faces()) if any(
            face.is_same(after) for after in prefix.latest_solid.faces()))
        support = make_reference(body.id, original, 'face', survivor, graph.body_names[body.id])
        plane = Feature.create('Surviving plane', 'datum_plane', {'face': support}, body.id)
        graph = FeatureGraph([body, plane, move])
        before = graph.to_data()
        updated = insert_timeline_fillet(graph, 1, 0, 1.)
        fillet = updated.features[1]
        self.assertEqual(fillet.kind, 'fillet')
        self.assertEqual(updated.features[2].parameters['face']['feature_id'], fillet.id)
        self.assertEqual(updated.features[-1].id, move.id)
        self.assertEqual(updated.features[-1].input_id, fillet.id)
        self.assertLess(updated.latest_solid.volume, graph.latest_solid.volume - .001)
        self.assertLess((updated.results[plane.id].origin - graph.results[plane.id].origin).length, 1.e-7)
        cold = FeatureGraph.from_data(updated.to_data())
        self.assertAlmostEqual(cold.latest_solid.volume, updated.latest_solid.volume)
        self.assertEqual(graph.to_data(), before)

    def test_invalidated_edge_reference_is_not_guessed(self):
        body, move, graph = self.stock()
        stock = graph.results[body.id]
        ref = make_reference(body.id, stock, 'edge', 0, graph.body_names[body.id])
        existing = Feature.create('Existing Fillet', 'fillet', {'edges': [ref], 'radius': .5}, body.id)
        graph = FeatureGraph([body, existing])
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Existing Fillet'):
            insert_timeline_fillet(graph, 1, 0, 1.)
        self.assertEqual(graph.to_data(), before)

    def test_later_independent_result_is_not_replaced(self):
        body, _, _ = self.stock()
        second = Feature.create('Other stock', 'primitive', {'type': 'box', 'dimensions': [2, 3, 5]})
        graph = FeatureGraph([body, second])
        with self.assertRaisesRegex(ValueError, 'independent solid'):
            insert_timeline_fillet(graph, 1, 0, 1.)


if __name__ == '__main__':
    unittest.main()
