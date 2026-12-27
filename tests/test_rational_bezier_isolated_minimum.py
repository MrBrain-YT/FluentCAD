"""Isolate one native minimum without admitting a tied second branch."""
from unittest import TestCase

import build123d as cad
import numpy as np
from scipy.optimize import brentq
from OCP.Geom import Geom_BezierSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array2OfReal
from OCP.gp import gp_Pnt

from UI.model.rational_bezier_isolated_minimum import _crop, _parts, certify_isolated_rational_minimum
from UI.model.sketch_bezier_point_projection import _value
from UI.model.sketch_rational_bezier_point_projection import (
    _RationalMetric, closest_rational_bezier_point, rational_bezier_point_domain,
)
from test_sketch_bezier_point_projection import make_face
from test_sketch_rational_bezier_point_projection import native_d1


def double_well():
    poles, weights = TColgp_Array2OfPnt(1, 3, 1, 2), TColStd_Array2OfReal(1, 3, 1, 2)
    for i, j in np.ndindex(3, 2):
        poles.SetValue(i+1, j+1, gp_Pnt(float(i-1), float(2*j-1), -1. if i == 1 else 1.))
        weights.SetValue(i+1, j+1, 1.025 if i == 1 else 1.)
    chart = Geom_BezierSurface(poles, weights)
    _, points, weights = rational_bezier_point_domain(make_face(chart))
    return chart, points, weights


def metric_for(source):
    chart, points, weights = double_well()
    residual = points - np.asarray(tuple(source))
    scale = max(1., float(np.max(np.abs(residual))))
    return chart, _RationalMetric.from_nets(residual/scale, weights), scale


class IsolatedRationalMinimumTest(TestCase):
    def test_homogeneous_subdivision_preserves_exact_interior_and_cut_edges(self):
        chart, points, weights = double_well()
        net = np.concatenate((points*weights, weights), axis=2)
        bounds = (.18, .64, .11, .83)
        child_points, child_weights = _parts(_crop(net, bounds))
        for uv in ((0., 0.), (1., 1.), (.38, .61), (0., .27), (.82, 1.)):
            parent = tuple(low+(high-low)*value
                           for value, low, high in zip(uv, bounds[::2], bounds[1::2], strict=True))
            evaluated = _value(child_points*child_weights, uv)/_value(child_weights, uv)[0]
            np.testing.assert_allclose(evaluated, chart.Value(*parent).Coord(), atol=3.e-12, rtol=0.)

    def test_separated_second_local_minimum_cannot_win_the_global_certificate(self):
        source = cad.Vector(.21, .2, 1.25)
        chart, metric, scale = metric_for(source)
        with self.assertRaisesRegex(ValueError, 'unique nearest point'):
            metric.positivity_margin()
        result = certify_isolated_rational_minimum(metric, scale)
        self.assertGreater(result.local_margin, 0.)
        self.assertGreater(result.outside_boxes, 4)
        v = (source.Y+1.)/2.

        def gradient(u):
            point, tangent, _ = native_d1(chart, (u, v))
            return (point-source).dot(tangent)

        # The weighted surface is a cylinder in v. Enumerate native
        # stationary u candidates independently along its verified meridian.
        grid = np.linspace(0., 1., 301)
        roots = [brentq(gradient, low, high) for low, high in zip(grid[:-1], grid[1:], strict=True)
                 if gradient(low)*gradient(high) < 0.]
        expected = min([0., 1., *roots], key=lambda u: (cad.Vector(chart.Value(u, v).Coord())-source).length)
        np.testing.assert_allclose(result.uv, (expected, v), atol=2.e-9, rtol=0.)
        self.assertGreater(expected, .85)

    def test_actual_weighted_face_accepts_only_the_certified_root_not_its_second_well(self):
        source = cad.Vector(.21, .2, 1.25)
        chart, metric, _ = metric_for(source)
        with self.assertRaisesRegex(ValueError, 'unique nearest point'):
            metric.positivity_margin()
        def station(u):
            p, direction, _ = native_d1(chart, (u, .6))
            return (p-source).dot(direction)
        u = brentq(station, .82, .99)
        face = make_face(chart)
        result = closest_rational_bezier_point(source, face)
        np.testing.assert_allclose(result.uv, (u, .6), atol=2.e-9, rtol=0.)
        expected = cad.Vector(chart.Value(u, .6).Coord())
        self.assertLess((expected-result.point).length, 2.e-8)
        self.assertAlmostEqual((source-result.point).length, face.distance_to(cad.Vertex(*source)), places=9)
        with self.assertRaisesRegex(ValueError, 'unique nearest point'):
            closest_rational_bezier_point(cad.Vector(0., .2, 1.25), face)

    def test_true_authoring_boundary_can_own_the_unique_minimum(self):
        _, metric, scale = metric_for(cad.Vector(1.8, .4, .95))
        proof = certify_isolated_rational_minimum(metric, scale)
        self.assertEqual(proof.uv[0], 1.)
        self.assertEqual(proof.bounds[1], 1.)
        self.assertAlmostEqual(proof.uv[1], .7, places=9)

    def test_distinct_equal_minima_remain_uncertified(self):
        _, metric, scale = metric_for(cad.Vector(0., .2, 1.25))
        with self.assertRaisesRegex(ValueError, 'unique nearest point'):
            certify_isolated_rational_minimum(metric, scale)
