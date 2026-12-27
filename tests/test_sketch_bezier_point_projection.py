"""Unique metric feet on native polynomial Bézier patches, including boundaries."""
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BezierSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array2OfReal
from OCP.gp import gp_Pnt

from UI.model.sketch_bezier_point_projection import (
    _Metric, _elevate, _tensor_dot, _value, bezier_point_domain, closest_bezier_point,
)
from test_sketch_spherical_sector_point import FRAME, both_sides


def curved_chart(frame=FRAME, weighted=False):
    poles = TColgp_Array2OfPnt(1, 3, 1, 3)
    weights = TColStd_Array2OfReal(1, 3, 1, 3)
    # Exact coefficients of an independent polynomial z=1.3u²+.6uv-.5v².
    for i, j in np.ndindex(3, 3):
        value = 1.3*(i == 2)+.6*(i/2.)*(j/2.)-.5*(j == 2)
        point = frame.from_local_coords((6.*i, 4.5*j, value))
        poles.SetValue(i+1, j+1, gp_Pnt(*point))
        weights.SetValue(i+1, j+1, 1.7 if (i, j) == (1, 1) else 1.)
    return Geom_BezierSurface(poles, weights) if weighted else Geom_BezierSurface(poles)


def make_face(chart, trim=(0., 1., 0., 1.)):
    return cad.Face(BRepBuilderAPI_MakeFace(chart, *trim, 1.e-7).Face())


def polynomial(u, v, frame=FRAME):
    point = frame.from_local_coords((12.*u, 9.*v, 1.3*u*u+.6*u*v-.5*v*v))
    du = frame.x_dir*12. + frame.z_dir*(2.6*u+.6*v)
    dv = frame.y_dir*9. + frame.z_dir*(.6*u-v)
    return point, du, dv, du.cross(dv).normalized()


class BezierPointProjectionTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((actual-expect).length, 2.e-8)

    def test_exact_native_interior_projection_on_tilted_and_reversed_chart(self):
        for face in both_sides(make_face(curved_chart())):
            for u, v, height in ((.37, .62, 1.1), (.12, .29, -.8), (.81, .1, 2.5), (.7, .83, 0.)):
                with self.subTest(u=u, v=v):
                    target, _, _, normal = polynomial(u, v)
                    foot = closest_bezier_point(target+normal*height, face)
                    self.assert_point(foot.point, target)
                    self.assertAlmostEqual(foot.uv[0], u, places=8)
                    self.assertAlmostEqual(foot.uv[1], v, places=8)
                    self.assertEqual(foot.role, 'bezier-interior')

    def test_cubic_patch_has_verified_off_center_normal_projection_without_using_tessellation(self):
        poles = TColgp_Array2OfPnt(1, 4, 1, 4)
        for i, j in np.ndindex(4, 4):
            z = .8*(i == 3)-.6*(j == 3)+.45*(i/3.)*(j/3.)
            point = FRAME.from_local_coords((4.*i, 3.*j, z))
            poles.SetValue(i+1, j+1, gp_Pnt(*point))
        face = make_face(Geom_BezierSurface(poles))
        for u, v in ((.0026, .983), (.918, .772), (.61, .0041)):
            with self.subTest(u=u, v=v):
                z = .8*u**3-.6*v**3+.45*u*v
                target = FRAME.from_local_coords((12.*u, 9.*v, z))
                du = FRAME.x_dir*12. + FRAME.z_dir*(2.4*u*u+.45*v)
                dv = FRAME.y_dir*9. + FRAME.z_dir*(-1.8*v*v+.45*u)
                normal = du.cross(dv).normalized()
                foot = closest_bezier_point(target+normal*1.35, face)
                self.assertEqual(foot.role, 'bezier-interior')
                self.assert_point(foot.point, target)

    def test_active_edge_and_corner_are_metric_solutions_not_uv_rounding(self):
        for face in both_sides(make_face(curved_chart())):
            target, du, dv, normal = polynomial(0., .62)
            outward = -(du-dv.normalized()*du.dot(dv.normalized())).normalized()
            source = target+normal*1.1+outward*.8
            result = closest_bezier_point(source, face)
            self.assert_point(result.point, target)
            self.assertEqual(result.role, 'u-min')
            self.assertEqual(result.uv[0], 0.)

            target, du, dv, normal = polynomial(.37, 1.)
            outward = (dv-du.normalized()*dv.dot(du.normalized())).normalized()
            source = target-normal*.7+outward*.9
            result = closest_bezier_point(source, face)
            self.assert_point(result.point, target)
            self.assertEqual(result.role, 'v-max')
            self.assertEqual(result.uv[1], 1.)

            target, _, _, normal = polynomial(1., 0.)
            source = target+normal*.8+FRAME.x_dir*1.2-FRAME.y_dir*1.4
            result = closest_bezier_point(source, face)
            self.assert_point(result.point, target)
            self.assertEqual(result.uv, (1., 0.))
            self.assertEqual(result.role, 'u-max/v-min')
            for probe_u in (0., .2, .65, .95, 1.):
                for probe_v in (0., .4, .75, .9, 1.):
                    p, *_ = polynomial(probe_u, probe_v)
                    self.assertGreaterEqual((p-source).length+1.e-10, (target-source).length)

    def test_tensor_product_and_degree_elevation_preserve_dot_everywhere(self):
        first = np.arange(18., dtype=float).reshape(3, 2, 3)/7.
        second = np.arange(24., dtype=float).reshape(2, 4, 3)[::-1]/11.
        product = _tensor_dot(first, second)
        self.assertEqual(product.shape, (4, 5))
        elevated = _elevate(product, (6, 8))
        for u, v in ((0., 0.), (1., 0.), (.37, .62), (0., .24), (1., 1.), (.7, .56)):
            uv = u, v
            metric = float(_value(first, uv)@_value(second, uv))
            self.assertAlmostEqual(float(_value(product[..., None], uv)[0]), metric, places=12)
            self.assertAlmostEqual(float(_value(elevated[..., None], uv)[0]), metric, places=12)

    def test_positive_margin_is_conservative_against_independent_gradient_derivatives(self):
        chart, net = bezier_point_domain(make_face(curved_chart(cad.Plane.XY)))
        source = cad.Vector(3., 1.8, 2.4)
        control = net - np.asarray(tuple(source))
        metric = _Metric.from_net(control)
        margin = metric.positivity_margin()
        self.assertGreater(margin, 20.)
        for u, v in ((.12, .24), (.4, .3), (.68, .74), (.9, .92)):
            uv = np.array([u, v])
            hessian = []
            for direction in np.eye(2):
                hessian.append((metric.objective(uv+direction*1.e-5)[1]
                                - metric.objective(uv-direction*1.e-5)[1])/(2.e-5))
            self.assertGreaterEqual(float(np.linalg.eigvalsh(np.asarray(hessian))[0])+1.e-7, margin)
        self.assert_point(cad.Vector(chart.Value(.4, .6).Coord()), polynomial(.4, .6, cad.Plane.XY)[0])

    def test_true_two_minima_do_not_return_an_arbitrary_cad_vertex(self):
        poles = TColgp_Array2OfPnt(1, 3, 1, 2)
        for i, j in np.ndindex(3, 2):
            # x=2u−1, y=2v−1, z=x². Source at (0,0,1.25)
            # gives two analytic minimizers x=±sqrt(.75), y=0.
            poles.SetValue(i+1, j+1, gp_Pnt(i-1., 2.*j-1., (1., -1., 1.)[i]))
        face = make_face(Geom_BezierSurface(poles))
        source = cad.Vector(0., 0., 1.25)
        first = cad.Vector(-np.sqrt(.75), 0., .75)
        second = cad.Vector(np.sqrt(.75), 0., .75)
        self.assertAlmostEqual(face.distance_to(cad.Vertex(*first)), 0.)
        self.assertAlmostEqual(face.distance_to(cad.Vertex(*second)), 0.)
        self.assertAlmostEqual((source-first).length, (source-second).length)
        self.assertAlmostEqual(face.distance_to(cad.Vertex(*source)), (source-first).length, places=7)
        with self.assertRaisesRegex(ValueError, 'certify a unique nearest point'):
            closest_bezier_point(source, face)

    def test_rectangular_subset_rational_chart_and_non_bezier_face_are_not_silently_admitted(self):
        for face in (make_face(curved_chart(), trim=(.1, 1., 0., .8)),
                     make_face(curved_chart(weighted=True)), cad.Face.make_rect(10., 10.)):
            with self.subTest(face=face), self.assertRaisesRegex(ValueError, 'full nonrational'):
                bezier_point_domain(face)
        with self.assertRaisesRegex(ValueError, 'finite standalone'):
            closest_bezier_point(cad.Vector(0., float('nan'), 0.), make_face(curved_chart()))
