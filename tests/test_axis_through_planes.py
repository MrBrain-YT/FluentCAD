"""Exact plane intersections and rejection of degenerate cases."""
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.construction_geometry import axis_through_planes


class AxisThroughPlanesTest(unittest.TestCase):
    def test_oblique_axis_satisfies_both_plane_equations_along_its_length(self):
        a = cad.Plane((12.3, -4.9, 5.2), z_dir=(1, 2, 3))
        b = cad.Plane((-3.8, 2.2, 1.9), z_dir=(2, -3, 4))
        axis = axis_through_planes(a, b)
        for station in (-100., 0., 100.):
            point = axis.position + axis.direction * station
            self.assertAlmostEqual((point - a.origin).dot(a.z_dir), 0., delta=1e-9)
            self.assertAlmostEqual((point - b.origin).dot(b.z_dir), 0., delta=1e-9)

    def test_parallel_and_coincident_are_distinct_rejections(self):
        first = cad.Plane((0, 0, 5), z_dir=(0, 0, 1))
        with self.assertRaisesRegex(ValueError, 'Parallel'):
            axis_through_planes(first, cad.Plane((0, 0, 8), z_dir=(0, 0, -1)))
        with self.assertRaisesRegex(ValueError, 'Coincident'):
            axis_through_planes(first, cad.Plane((5, 7, 5), z_dir=(0, 0, -1)))
