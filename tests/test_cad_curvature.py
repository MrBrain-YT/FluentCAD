import unittest

import build123d as cad
import numpy as np

from UI.model.cad_curvature import SurfaceEvaluator, edge_comb


def midpoint(adaptor):
    return ((adaptor.FirstUParameter() + adaptor.LastUParameter()) / 2.,
            (adaptor.FirstVParameter() + adaptor.LastVParameter()) / 2.)


class FaceCurvatureTest(unittest.TestCase):
    def test_sphere_cylinder_plane_and_torus(self):
        for shape, face_type, expected in (
            (cad.Sphere(4.), cad.GeomType.SPHERE, (.25, .25, .0625)),
            (cad.Cylinder(4., 8.), cad.GeomType.CYLINDER, (0., .25, 0.)),
            (cad.Box(2, 2, 4), cad.GeomType.PLANE, (0., 0., 0.)),
            (cad.Torus(8., 2.), cad.GeomType.TORUS, (-1./6, .5, -1./12)),
        ):
            with self.subTest(face_type=face_type):
                face = next(face for face in shape.faces() if face.geom_type == face_type)
                evaluator = SurfaceEvaluator(face)
                k = evaluator.sample(*midpoint(evaluator.adaptor))
                np.testing.assert_allclose((k.minimum_per_mm, k.maximum_per_mm, k.gaussian_per_mm2), expected,
                                           atol=1e-10)

    def test_inner_cylindrical_wall_has_opposite_signed_principal_value(self):
        shape = cad.Box(10., 10., 8.) - cad.Cylinder(2., 10.)
        face = next(face for face in shape.faces() if face.geom_type == cad.GeomType.CYLINDER)
        evaluator = SurfaceEvaluator(face)
        k = evaluator.sample(*midpoint(evaluator.adaptor))
        self.assertAlmostEqual(k.minimum_per_mm, -.5)
        self.assertEqual(k.maximum_per_mm, 0.)


class EdgeCurvatureTest(unittest.TestCase):
    def test_straight_and_circle_have_expected_curvature_and_direction(self):
        line = cad.Edge.make_line((0., 0., 0.), (5., 0., 0.))
        self.assertTrue(all(tooth.magnitude_per_mm == 0. for tooth in edge_comb(line, 5)))
        circle = cad.Edge.make_circle(radius=4., start_angle=15., end_angle=135.)
        teeth = edge_comb(circle, 7)
        for tooth in teeth:
            self.assertAlmostEqual(tooth.magnitude_per_mm, .25)
            np.testing.assert_allclose(tooth.vector_per_mm, -np.asarray(tooth.point_mm) / 16., atol=1e-10)
        distances = np.linalg.norm(np.diff([tooth.point_mm for tooth in teeth], axis=0), axis=1)
        np.testing.assert_allclose(distances, np.full(6, distances[0]), atol=1e-10)

    def test_spline_teeth_vary_and_invalid_count_is_rejected(self):
        curve = cad.Edge.make_spline([(0, 0), (1, 0.6), (2, 2), (3, 5)])
        values = [tooth.magnitude_per_mm for tooth in edge_comb(curve, 11)]
        self.assertTrue(all(x is not None for x in values))
        self.assertGreater(max(values) - min(values), .02)
        with self.assertRaises(ValueError):
            edge_comb(curve, 251)
