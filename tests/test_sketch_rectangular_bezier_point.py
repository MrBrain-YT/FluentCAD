"""Finite Bézier subtrims use the selected face, not the full support."""
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.Geom import Geom_BezierSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.gp import gp_Pnt

from UI.model.sketch_bezier_point_projection import (
    bezier_point_domain, closest_bezier_point, closest_rectangular_bezier_point,
    rectangular_bezier_point_domain,
)
from test_restore_polygonal_spline_domain import trim_uv_polygon
from test_sketch_bezier_point_projection import both_sides, curved_chart, make_face, polynomial
from test_spline_projection_openings import with_native_polygon_hole


class RectangularBezierPointTest(TestCase):
    def assert_foot(self, result, target, uv, role):
        self.assertLess((result.point-target).length, 2.e-8)
        np.testing.assert_allclose(result.uv, uv, atol=2.e-9, rtol=0.)
        self.assertEqual(result.role, role)

    def test_native_interior_normal_with_asymmetric_trim_in_both_orientations(self):
        for frame in (cad.Plane.XY, cad.Plane(origin=(29, -13, 22), x_dir=(2, 1, 0), z_dir=(-1, 2, 3))):
            for face in both_sides(make_face(curved_chart(frame), (.17, .81, .29, .72))):
                for u, v, height in ((.33, .61, 1.1), (.802, .298, -.7), (.181, .709, 2.4)):
                    with self.subTest(frame=frame, u=u, v=v):
                        target, _, _, normal = polynomial(u, v, frame)
                        result = closest_rectangular_bezier_point(target+normal*height, face)
                        self.assert_foot(result, target, (u, v), 'bezier-interior')

    def test_trim_boundary_is_a_metric_minimum_not_clamped_support_parameters(self):
        u, v = .31, .54
        target, du, dv, normal = polynomial(u, v)
        outward = -(du-dv.normalized()*du.dot(dv.normalized())).normalized()
        source = target+outward*1.6+normal*.9
        basis = curved_chart()
        free_foot = closest_bezier_point(source, make_face(basis))
        self.assertLess(free_foot.uv[0], u-.08)
        self.assertGreater(abs(free_foot.uv[1]-v), 1.e-5)
        for face in both_sides(make_face(basis, (u, .83, .11, .79))):
            result = closest_rectangular_bezier_point(source, face)
            self.assert_foot(result, target, (u, v), 'u-min')
            self.assertGreater((source-result.point).length, (source-free_foot.point).length)

    def test_all_four_local_edges_keep_their_original_native_parameters(self):
        trim = (.24, .81, .27, .73)
        face = make_face(curved_chart(), trim)
        for u, v, axis, sign, role in (
            (.24, .55, 0, -1., 'u-min'), (.81, .49, 0, 1., 'u-max'),
            (.42, .27, 1, -1., 'v-min'), (.61, .73, 1, 1., 'v-max'),
        ):
            with self.subTest(role=role):
                target, du, dv, normal = polynomial(u, v)
                along, tangent = (du, dv) if axis == 0 else (dv, du)
                tangent = tangent.normalized()
                exterior = (along-tangent*along.dot(tangent)).normalized()*sign
                result = closest_rectangular_bezier_point(target+exterior*.63-normal*1.1, face)
                self.assert_foot(result, target, (u, v), role)
                self.assertEqual(result.uv[axis], (u, v)[axis])

    def test_corner_constrains_both_directions_even_when_neither_native_coordinate_is_an_endpoint(self):
        for face in both_sides(make_face(curved_chart(cad.Plane.XY), (.22, .76, .34, .82))):
            target, _, _, normal = polynomial(.76, .34, cad.Plane.XY)
            source = target+normal*.6+cad.Vector(1.25, -1.7, 0.)
            foot = closest_rectangular_bezier_point(source, face)
            self.assert_foot(foot, target, (.76, .34), 'u-max/v-min')
            self.assertEqual(foot.uv, (.76, .34))
            self.assertAlmostEqual(face.distance_to(cad.Vertex(*source)), (source-target).length, places=8)

    def test_subtrim_has_unique_certified_solution_when_support_has_two_equal_minima(self):
        poles = TColgp_Array2OfPnt(1, 3, 1, 2)
        for i, j in np.ndindex(3, 2):
            poles.SetValue(i+1, j+1, gp_Pnt(i-1., 2.*j-1., (1., -1., 1.)[i]))
        chart = Geom_BezierSurface(poles)
        source = cad.Vector(0., 0., 1.25)
        left = make_face(chart, (.008, .115, .37, .82))
        right = make_face(chart, (.889, .988, .22, .84))
        with self.assertRaisesRegex(ValueError, 'unique nearest'):
            closest_bezier_point(source, make_face(chart))
        for sign, face in ((-1., left), (1., right)):
            x = sign*np.sqrt(.75)
            self.assert_foot(closest_rectangular_bezier_point(source, face),
                             cad.Vector(x, 0., .75), ((1.+x)/2., .5), 'bezier-interior')
        with self.assertRaisesRegex(ValueError, 'unique nearest'):
            closest_rectangular_bezier_point(source, make_face(chart, (.015, .985, .31, .72)))

    def test_source_on_native_boundary_and_proper_trim_that_shares_a_support_edge(self):
        face = make_face(curved_chart(), (0., .82, .17, .91))
        target, *_ = polynomial(0., .61)
        result = closest_rectangular_bezier_point(target, face)
        self.assert_foot(result, target, (0., .61), 'u-min')
        with self.assertRaisesRegex(ValueError, 'full nonrational'):
            bezier_point_domain(face)

    def test_rejects_full_rational_pierced_and_skew_trims_instead_of_using_bounding_box(self):
        bounds = (.16, .83, .19, .85)
        holed = with_native_polygon_hole(make_face(curved_chart(), bounds),
                                        ((.3, .31), (.44, .31), (.44, .47), (.3, .47)))
        skew = trim_uv_polygon(curved_chart(), ((.16, .23), (.81, .19), (.75, .85), (.21, .71)))
        for face in (make_face(curved_chart()), make_face(curved_chart(weighted=True), bounds),
                     holed, skew, cad.Face.make_rect(10., 8.)):
            with self.subTest(face=face), self.assertRaisesRegex(ValueError, 'proper nonrational'):
                rectangular_bezier_point_domain(face)
        for value in (float('nan'), float('inf'), 100_001.):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'finite standalone'):
                closest_rectangular_bezier_point(cad.Vector(value, 0., 0.), make_face(curved_chart(), bounds))
