"""Finite-edge intersection and associative Point Through Two Edges."""
from dataclasses import replace
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.joint_edge_intersection import edge_intersection_frame, finite_edge_intersection


class PointThroughTwoEdgesTest(unittest.TestCase):
    def test_exact_oblique_crossing_and_old_joint_frame(self):
        point = cad.Vector(2., -5., 3.)
        u, v = cad.Vector(1., 4., -2.), cad.Vector(3., -5., -2.)
        a = cad.Edge.make_line(point - u, point + u * 3)
        b = cad.Edge.make_line(point - v * 2, point + v)
        result = finite_edge_intersection(a, b)
        self.assertLess((result - point).length, 1e-9)
        self.assertLess((finite_edge_intersection(a.reversed(), b.reversed()) - point).length, 1e-9)
        frame = edge_intersection_frame(a, b)
        self.assertLess((frame.origin - point).length, 1e-9)
        self.assertEqual(tuple(frame.x_dir), (1., 0., 0.))
        self.assertEqual(tuple(frame.z_dir), (0., 0., 1.))

    def test_skew_extension_parallel_and_curved_inputs_fail(self):
        a = cad.Edge.make_line((-4, 0, 0), (4, 0, 0))
        cases = [
            (cad.Edge.make_line((-4, 2, 0), (4, 2, 0)), 'parallel'),
            (cad.Edge.make_line((1, -4, 2), (1, 2, 2)), 'skew'),
            (cad.Edge.make_line((8, -4, 0), (8, 2, 0)), 'extensions'),
            (cad.Edge.make_line((1, 2, 0), (1, 5, 0)), 'extensions'),
            (cad.Edge.make_three_point_arc((1, 0, 0), (0, 1, 0), (-1, 0, 0)), 'straight'),
        ]
        for b, error in cases:
            with self.subTest(error=error):
                with self.assertRaisesRegex(ValueError, error):
                    finite_edge_intersection(a, b)

    def test_body_local_refs_follow_two_distinct_bodies_and_drive_another_datum(self):
        a = Feature.create('Stock A', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        b = Feature.create('Stock B', 'primitive', {
            'type': 'box', 'dimensions': [2, 10, 2], 'position': [2, 4, 4],
        }, a.id)
        base = FeatureGraph([a, b])
        edges, names = base.latest_solid.edges(), base.body_names[b.id]
        positions = (cad.Vector(0, 4, 3), cad.Vector(1, 4, 3))
        indices = [next(i for i, edge in enumerate(edges) if (edge.center() - center).length < 1e-7)
                   for center in positions]
        refs = [make_reference(b.id, base.latest_solid, 'edge', i, names, body_frame=True) for i in indices]
        self.assertEqual(len({ref['body_id'] for ref in refs}), 2)
        point = Feature.create('Intersection', 'datum_point', {'method': 'point_two_edges', 'references': refs})
        axis = Feature.create('Axis from derived point', 'datum_axis', {
            'method': 'two_points',
            'references': [{'kind': 'datum_point', 'feature_id': point.id}, {'kind': 'coordinates', 'point': [1, 4, 9]}],
        })
        constructed = base.inserting(2, [point, axis])
        reopened = FeatureGraph.from_data(constructed.to_data())
        self.assertEqual(tuple(reopened.results[point.id]), (1., 4., 3.))
        moved = reopened.replacing(replace(b, parameters={**b.parameters, 'position': [4, 4, 4]}))
        self.assertEqual(tuple(moved.results[point.id]), (3., 4., 3.))
        self.assertEqual(tuple(moved.results[axis.id].position), (3., 4., 3.))
        with self.assertRaisesRegex(ValueError, 'skew'):
            reopened.replacing(replace(b, parameters={**b.parameters, 'position': [2, 4, 5]}))
