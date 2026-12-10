"""Transactional insertion of a body-changing operation into the Timeline."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.timeline_move import insert_timeline_move


def stock_chain():
    box = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [10, 12, 14]})
    prefix = FeatureGraph([box])
    stock = prefix.latest_solid
    names = prefix.body_names[box.id]
    face = max(range(len(stock.faces())), key=lambda index: stock.faces()[index].center().Z)
    datum = Feature.create('Stock top', 'datum_plane', {'face': make_reference(box.id, stock, 'face', face, names)}, box.id)
    sketch = Feature.create('Reference sketch', 'planar_sketch', {'entities': []}, datum.id)
    edge = make_reference(box.id, stock, 'edge', 0, names, body_frame=True)
    fillet = Feature.create('Edge fillet', 'fillet', {'radius': .5, 'edges': [edge]}, box.id)
    later = Feature.create('Later move', 'move', {'translation': [4, 0, 0]}, fillet.id)
    return FeatureGraph([box, datum, sketch, fillet, later])


class TimelineMoveInsertionTest(unittest.TestCase):
    def test_move_rebuilds_boolean_ready_stock_and_keeps_face_and_edge_references(self):
        graph = stock_chain()
        original = graph.to_data()
        box, datum, sketch, fillet, later = graph.features
        moved = insert_timeline_move(graph, 1, (5, -2, 3))
        operation = moved.features[1]
        self.assertEqual(operation.kind, 'move')
        self.assertEqual(operation.input_id, box.id)
        self.assertEqual([feature.id for feature in moved.features], [
            box.id, operation.id, datum.id, sketch.id, fillet.id, later.id])
        self.assertEqual(moved.features[2].parameters['face']['feature_id'], operation.id)
        edge = moved.features[4].parameters['edges'][0]
        self.assertEqual(edge['feature_id'], operation.id)
        self.assertEqual(edge['local']['feature_id'], operation.id)
        self.assertTrue(edge['body_frame'])
        self.assertEqual(moved.features[5].input_id, fillet.id)
        self.assertEqual(moved.body_names[operation.id], graph.body_names[box.id])
        self.assertEqual(moved.latest_solid_id, graph.latest_solid_id)
        self.assertEqual(tuple(moved.results[datum.id].origin - graph.results[datum.id].origin), (5., -2., 3.))
        for actual, expected in zip(tuple(moved.latest_solid.center() - graph.latest_solid.center()), (5, -2, 3)):
            self.assertAlmostEqual(actual, expected)
        self.assertAlmostEqual(moved.latest_solid.volume, graph.latest_solid.volume)
        rebuilt = FeatureGraph.from_data(moved.to_data())
        self.assertAlmostEqual(rebuilt.latest_solid.volume, moved.latest_solid.volume)
        self.assertEqual(graph.to_data(), original)

    def test_insertion_does_not_change_dependencies_before_marker(self):
        graph = stock_chain()
        box, datum, sketch, fillet, later = graph.features
        moved = insert_timeline_move(graph, 3, (5, -2, 3))
        self.assertEqual(moved.features[:3], (box, datum, sketch))
        self.assertEqual(moved.results[datum.id].origin, graph.results[datum.id].origin)
        self.assertEqual(moved.features[-2].input_id, moved.features[3].id)
        self.assertEqual(moved.features[-1], later)

    def test_independent_later_solid_and_empty_marker_are_rejected_without_mutating_graph(self):
        box = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [2, 3, 4]})
        replacement = Feature.create('Independent stock', 'primitive', {'type': 'box', 'dimensions': [3, 4, 5]})
        graph = FeatureGraph([box, replacement])
        original = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'later independent solid'):
            insert_timeline_move(graph, 1, (2, 0, 0))
        for step in (0, 2):
            with self.assertRaises(ValueError):
                insert_timeline_move(graph, step, (2, 0, 0))
        with self.assertRaisesRegex(ValueError, 'non-zero'):
            insert_timeline_move(graph, 1, (0, 0, 0))
        self.assertEqual(graph.to_data(), original)

    def test_failed_downstream_cut_does_not_replace_original_graph(self):
        box = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [10, 10, 10]})
        plane = Feature.create('Fixed plane', 'datum_plane', {'origin': [0, 0, 6]})
        sketch = Feature.create('Fixed circle', 'planar_sketch', {
            'entities': [{'type': 'circle', 'center': [0, 0], 'radius': 1}],
        }, plane.id)
        cut = Feature.create('Cut', 'extrude', {
            'distance': -12, 'operation': 'cut', 'base_id': box.id,
        }, sketch.id)
        graph = FeatureGraph([box, plane, sketch, cut])
        original = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Cut|intersect'):
            insert_timeline_move(graph, 1, (100, 0, 0))
        self.assertEqual(graph.to_data(), original)
        self.assertLess(graph.latest_solid.volume, graph.results[box.id].volume)


if __name__ == '__main__':
    unittest.main()
