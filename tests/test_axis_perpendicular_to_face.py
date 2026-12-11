"""An exact infinite axis normal to a planar support at a chosen finite point."""
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.construction_geometry import axis_perpendicular_to_plane, build_construction


class AxisPerpendicularTest(unittest.TestCase):
    def test_oblique_plane_keeps_initial_point_off_plane(self):
        plane = cad.Plane((4., -8., 13.), z_dir=(2., 3., -5.))
        point = cad.Vector(-5., 6., -7.)
        axis = axis_perpendicular_to_plane(plane, point)
        self.assertEqual(tuple(axis.position), tuple(point))
        self.assertAlmostEqual(axis.direction.dot(plane.z_dir), 1.)
        signed_distance = (point - plane.origin).dot(plane.z_dir)
        self.assertGreater(abs(signed_distance), 1.)
        projected = axis.position - axis.direction * signed_distance
        self.assertAlmostEqual((projected - plane.origin).dot(plane.z_dir), 0., delta=1e-9)

    def test_rejects_nonplanar_or_unassociated_inputs(self):
        with self.assertRaisesRegex(ValueError, 'planar'):
            axis_perpendicular_to_plane(cad.Sphere(3.).faces()[0], cad.Vector(0, 0, 2))
        with self.assertRaisesRegex(ValueError, 'vertex'):
            axis_perpendicular_to_plane(cad.Plane.XY, None)
        with self.assertRaisesRegex(ValueError, 'planar face or reference'):
            build_construction('datum_axis', {'method': 'axis_normal_through_point', 'references': [
                {'kind': 'plane', 'origin': [0, 0, 0], 'normal': [0, 0, 1]},
                {'kind': 'coordinates', 'point': [1, 2, 3]},
            ]}, {}, {}, float)
