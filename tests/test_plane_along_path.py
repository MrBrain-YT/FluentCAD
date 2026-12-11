"""Analytic placement, frames and scope failures for a single path edge."""
import math
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.plane_along_path import plane_along_edge


class PlaneAlongPathTest(unittest.TestCase):
    def test_circular_arc_uses_exact_arc_length_and_fixed_binormal(self):
        arc = cad.Edge.make_three_point_arc((10., 0., 0.), (math.sqrt(50), math.sqrt(50), 0.), (0., 10., 0.))
        start = cad.Vector(10, 0, 0)
        mid = plane_along_edge(arc, start, 'distance', 10 * math.pi / 4)
        self.assertAlmostEqual(mid.origin.X, math.sqrt(50))
        self.assertAlmostEqual(mid.origin.Y, math.sqrt(50))
        self.assertAlmostEqual(mid.z_dir.dot(cad.Vector(-1, 1, 0).normalized()), 1.)
        self.assertAlmostEqual(abs(mid.x_dir.Z), 1.)
        reopened = plane_along_edge(arc.reversed(), start, 'relative', .5)
        self.assertLess((reopened.origin - mid.origin).length, 1e-8)
        self.assertAlmostEqual(reopened.z_dir.dot(mid.z_dir), 1.)

    def test_endpoints_and_rigid_body_frame_follow_the_edge(self):
        rigid = cad.Pos(13, -5, 8) * cad.Rot(30, 45, 60)
        edge = cad.Edge.make_line((0., 0., 0.), (0., 8., 0.)).moved(rigid)
        start, end = edge.position_at(0), edge.position_at(1)
        a = plane_along_edge(edge, start, 'relative', 0., body_frame=rigid)
        b = plane_along_edge(edge, start, 'relative', 1., body_frame=rigid)
        self.assertLess((a.origin - start).length, 1e-9)
        self.assertLess((b.origin - end).length, 1e-9)
        self.assertAlmostEqual(a.z_dir.dot((end - start).normalized()), 1.)
        self.assertAlmostEqual(a.x_dir.dot(b.x_dir), 1.)

    def test_invalid_position_stale_start_and_closed_loop_rejected(self):
        edge = cad.Edge.make_line((0, 0, 0), (5, 0, 0))
        start = cad.Vector(0, 0, 0)
        with self.assertRaisesRegex(ValueError, 'between 0 and 1'):
            plane_along_edge(edge, start, 'relative', 1.01)
        with self.assertRaisesRegex(ValueError, 'within'):
            plane_along_edge(edge, start, 'distance', 5.25)
        with self.assertRaisesRegex(ValueError, 'unambiguous endpoint'):
            plane_along_edge(edge, cad.Vector(1, 0, 0), 'relative', .2)
        with self.assertRaisesRegex(ValueError, 'open straight edge'):
            plane_along_edge(cad.Edge.make_circle(3.), cad.Vector(3, 0, 0), 'relative', .2)
