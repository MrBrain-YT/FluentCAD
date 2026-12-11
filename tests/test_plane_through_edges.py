"""Exact plane construction from analytic linear edges."""
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.construction_geometry import plane_through_edges


class PlaneThroughEdgesTest(unittest.TestCase):
    def assert_contains(self, plane, *edges):
        for edge in edges:
            for end in (0, 1):
                self.assertLess(abs((edge.position_at(end) - plane.origin).dot(plane.z_dir)), 1e-9)

    def test_distinct_parallel_edges_on_oblique_plane(self):
        first = cad.Edge.make_line((1, 0, 0), (5, 0, 0))
        second = cad.Edge.make_line((-1, 3, 4), (6, 3, 4))
        plane = plane_through_edges(first, second)
        self.assert_contains(plane, first, second)
        self.assertAlmostEqual(abs(plane.z_dir.Z), .6)
        reversed_plane = plane_through_edges(first.reversed(), second.reversed())
        self.assertAlmostEqual(plane.z_dir.dot(reversed_plane.z_dir), 1.)
        self.assertLess((plane.origin - reversed_plane.origin).length, 1e-9)

    def test_intersecting_support_lines_and_concurrent_edges(self):
        first = cad.Edge.make_line((2, 0, 0), (5, 0, 0))
        second = cad.Edge.make_line((0, 3, 0), (0, 6, 0))
        self.assert_contains(plane_through_edges(first, second), first, second)
        ray = cad.Edge.make_line((5, 0, 0), (5, 0, 7))
        self.assert_contains(plane_through_edges(first, ray), first, ray)

    def test_collinear_skew_and_curved_edges_rejected(self):
        first = cad.Edge.make_line((2, 0, 0), (5, 0, 0))
        disjoint = cad.Edge.make_line((6, 0, 0), (8, 0, 0))
        with self.assertRaisesRegex(ValueError, 'Collinear'):
            plane_through_edges(first, disjoint)
        skew = cad.Edge.make_line((0, 2, 1), (0, 5, 1))
        with self.assertRaisesRegex(ValueError, 'skew'):
            plane_through_edges(first, skew)
        with self.assertRaisesRegex(ValueError, 'two straight'):
            plane_through_edges(first, cad.Edge.make_circle(3.))
