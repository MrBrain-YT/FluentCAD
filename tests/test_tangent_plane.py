"""Numerical coverage for exact tangent construction planes."""
import math
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.construction_geometry import tangent_plane


class TangentPlaneTest(unittest.TestCase):
    def test_tangent_to_oblique_cylinder_at_exact_radius(self):
        body = cad.Cylinder(3., 11.).moved(cad.Pos(7., 8., 5.) * cad.Rot(12., 35., -27.))
        face = next(face for face in body.faces() if face.geom_type == cad.GeomType.CYLINDER)
        axis = face.axis_of_rotation
        first, second = (tangent_plane(face, angle) for angle in (0., 120.))
        for plane in first, second:
            displacement = plane.origin - axis.position
            radial = displacement - axis.direction * displacement.dot(axis.direction)
            self.assertAlmostEqual(radial.length, 3.)
            self.assertAlmostEqual(plane.z_dir.dot(radial.normalized()), 1.)
            self.assertAlmostEqual(plane.z_dir.dot(axis.direction), 0.)
            self.assertLess(face.distance_to(cad.Vertex(*plane.origin)), 1.e-8)
        self.assertAlmostEqual(first.z_dir.dot(second.z_dir), math.cos(math.radians(120.)))

    def test_outside_trim_and_non_cylindrical_face_rejected(self):
        body = cad.Cylinder(3., 11., arc_size=90)
        face = next(face for face in body.faces() if face.geom_type == cad.GeomType.CYLINDER)
        tangent = tangent_plane(face, 30.)
        self.assertLess(face.distance_to(cad.Vertex(*tangent.origin)), 1.e-8)
        with self.assertRaisesRegex(ValueError, 'outside'):
            tangent_plane(face, 90.)
        with self.assertRaisesRegex(ValueError, 'cylindrical'):
            tangent_plane(cad.Box(1, 2, 3).faces()[0], 20.)
