"""Weighted native metric feet and independent derivative checks."""
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.Geom import Geom_BezierSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array2OfReal
from OCP.gp import gp_Pnt, gp_Vec
from scipy.optimize import brentq

from UI.model.sketch_bezier_point_projection import closest_bezier_point
from UI.model.sketch_rational_bezier_point_projection import (
    _RationalMetric, closest_rational_bezier_point, closest_rectangular_rational_bezier_point,
    rational_bezier_point_domain, rectangular_rational_bezier_point_domain,
)
from test_sketch_bezier_point_projection import curved_chart, make_face
from test_sketch_spherical_sector_point import FRAME, both_sides


def weighted(*, variation=1.045, curved=True, frame=FRAME):
    poles, weights = TColgp_Array2OfPnt(1, 3, 1, 3), TColStd_Array2OfReal(1, 3, 1, 3)
    for i, j in np.ndindex(3, 3):
        z = (.6*(i == 2)-.42*(j == 2)+.34*i*j/4.) if curved else 0.
        poles.SetValue(i+1, j+1, gp_Pnt(*frame.from_local_coords((6.*i, 4.5*j, z))))
        weights.SetValue(i+1, j+1, variation if (i, j) == (1, 1) else 1.)
    return Geom_BezierSurface(poles, weights)


def native_d1(chart, uv):
    p, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
    chart.D1(*uv, p, du, dv)
    return tuple(cad.Vector(item.Coord()) for item in (p, du, dv))


class RationalBezierPointProjectionTest(TestCase):
    def assert_point(self, estimate, expected):
        self.assertLess((estimate - expected).length, 2.e-8)

    def test_normal_projection_and_active_edge_on_both_native_face_orientations(self):
        chart = weighted()
        for face in both_sides(make_face(chart)):
            for uv, height in (((.32, .65), 1.2), ((.91, .14), -.7), ((.03, .48), .45)):
                with self.subTest(uv=uv, height=height):
                    p, du, dv = native_d1(chart, uv)
                    foot = closest_rational_bezier_point(p+du.cross(dv).normalized()*height, face)
                    self.assertEqual(foot.role, 'rational-bezier-interior')
                    self.assert_point(foot.point, p)
                    np.testing.assert_allclose(foot.uv, uv, atol=2.e-9, rtol=0.)
            p, du, dv = native_d1(chart, (0., .56))
            outward = -(du-dv*(du.dot(dv)/dv.dot(dv))).normalized()
            foot = closest_rational_bezier_point(p+.65*outward+1.1*du.cross(dv).normalized(), face)
            self.assertEqual(foot.role, 'u-min')
            self.assertEqual(foot.uv[0], 0.)
            self.assert_point(foot.point, p)

    def test_planar_distortion_changes_parameters_but_not_the_world_foot(self):
        face = make_face(weighted(curved=False, frame=cad.Plane.XY))
        foot = closest_rational_bezier_point(cad.Vector(4., 2., 2.1), face)
        self.assert_point(foot.point, cad.Vector(4., 2., 0.))
        self.assertGreater(abs(foot.uv[0]-1./3.), 1.e-5)
        self.assertGreater(abs(foot.uv[1]-2./9.), 1.e-5)
        corner = closest_rational_bezier_point(cad.Vector(13.2, -1., .8), face)
        self.assertEqual(corner.uv, (1., 0.))
        self.assertEqual(corner.role, 'u-max/v-min')
        self.assert_point(corner.point, cad.Vector(12., 0., 0.))

    def test_bernstein_margin_bounds_independent_native_hessian_differences(self):
        chart, poles, weights = rational_bezier_point_domain(make_face(weighted(frame=cad.Plane.XY)))
        source = cad.Vector(4., 3., .7)
        metric = _RationalMetric.from_nets(poles - np.asarray(tuple(source)), weights)
        margin = metric.positivity_margin()
        self.assertGreater(margin, 5.)

        def gradient(uv):
            p, du, dv = native_d1(chart, uv)
            return np.asarray(((p-source).dot(du), (p-source).dot(dv)))

        for uv in (np.array([.1, .12]), np.array([.43, .58]), np.array([.87, .76])):
            expected = np.stack([(gradient(uv+axis*2.e-5)-gradient(uv-axis*2.e-5))/(4.e-5)
                                 for axis in np.eye(2)], axis=1)
            np.testing.assert_allclose(metric.objective(uv)[1], gradient(uv), atol=2.e-9, rtol=0.)
            np.testing.assert_allclose(metric.hessian(uv), expected, atol=2.e-6, rtol=0.)
            self.assertGreaterEqual(float(np.linalg.eigvalsh(expected)[0]) + 2.e-6, margin)

    def test_nonconvex_weighted_face_refuses_two_competing_minima(self):
        poles, weights = TColgp_Array2OfPnt(1, 3, 1, 2), TColStd_Array2OfReal(1, 3, 1, 2)
        for i, j in np.ndindex(3, 2):
            poles.SetValue(i+1, j+1, gp_Pnt(float(i-1), float(2*j-1), -1. if i == 1 else 1.))
            weights.SetValue(i+1, j+1, 1.025 if i == 1 else 1.)
        chart = Geom_BezierSurface(poles, weights)
        source = cad.Vector(0., 0., 1.25)
        center = (cad.Vector(chart.Value(.5, .5).Coord())-source).length
        for u in (.12, .88):
            self.assertLess((cad.Vector(chart.Value(u, .5).Coord())-source).length, center)
        with self.assertRaisesRegex(ValueError, 'unique nearest point'):
            closest_rational_bezier_point(source, make_face(chart))

    def test_wrong_domain_fails_closed_and_the_old_polynomial_tool_does_not_change(self):
        source = cad.Vector(3., 2., 1.)
        for face in (make_face(curved_chart()), make_face(weighted(), (.1, .9, .1, .8)),
                     make_face(weighted(variation=18.))):
            with self.subTest(face=face), self.assertRaisesRegex(ValueError, 'full positive-weight'):
                closest_rational_bezier_point(source, face)
        with self.assertRaisesRegex(ValueError, 'full nonrational'):
            closest_bezier_point(source, make_face(weighted()))


class RectangularRationalBezierPointProjectionTest(TestCase):
    assert_point = RationalBezierPointProjectionTest.assert_point
    def test_subtrim_returns_original_native_uv_for_interior_and_cut_edge(self):
        chart = weighted()
        face = make_face(chart, (.17, .83, .21, .74))
        _, _, _, trim = rectangular_rational_bezier_point_domain(face)
        for side in both_sides(face):
            native = (.64, .31)
            point, du, dv = native_d1(chart, native)
            foot = closest_rectangular_rational_bezier_point(point+.54*du.cross(dv).normalized(), side)
            self.assert_point(foot.point, point)
            self.assertEqual(foot.role, 'rational-bezier-interior')
            np.testing.assert_allclose(foot.uv, native, atol=2.e-9, rtol=0.)

            native = (trim[1], .5)
            point, du, dv = native_d1(chart, native)
            outward = (du-dv*(du.dot(dv)/dv.dot(dv))).normalized()
            foot = closest_rectangular_rational_bezier_point(point+.9*outward+.45*du.cross(dv).normalized(), side)
            self.assert_point(foot.point, point)
            self.assertEqual(foot.role, 'u-max')
            self.assertEqual(foot.uv[0], trim[1])
            self.assertAlmostEqual(foot.uv[1], native[1], places=9)

    def test_subtrim_can_certify_one_minimum_when_full_weighted_support_cannot(self):
        poles, weights = TColgp_Array2OfPnt(1, 3, 1, 2), TColStd_Array2OfReal(1, 3, 1, 2)
        for i, j in np.ndindex(3, 2):
            poles.SetValue(i+1, j+1, gp_Pnt(float(i-1), float(2*j-1), -1. if i == 1 else 1.))
            weights.SetValue(i+1, j+1, 1.025 if i == 1 else 1.)
        chart = Geom_BezierSurface(poles, weights)
        source = cad.Vector(0., 0., 1.25)
        with self.assertRaisesRegex(ValueError, 'unique nearest point'):
            closest_rational_bezier_point(source, make_face(chart))
        face = make_face(chart, (.81, .986, .16, .88))

        def station(u):
            point, tangent, _ = native_d1(chart, (u, .5))
            return (point-source).dot(tangent)

        u = brentq(station, .81, .986)
        expected, _, _ = native_d1(chart, (u, .5))
        result = closest_rectangular_rational_bezier_point(source, face)
        self.assert_point(result.point, expected)
        np.testing.assert_allclose(result.uv, (u, .5), atol=2.e-9, rtol=0.)

    def test_exact_full_route_and_unweighted_subtrim_cannot_enter_the_weighted_subtrim_mode(self):
        source = cad.Vector(1., 1., 2.)
        for face in (make_face(weighted()), make_face(curved_chart(), (.17, .83, .21, .74))):
            with self.subTest(face=face), self.assertRaisesRegex(ValueError, 'proper positive-weight'):
                closest_rectangular_rational_bezier_point(source, face)
