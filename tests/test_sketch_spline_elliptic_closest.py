"""Finite material and native rational locus checks for elliptical faces."""
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.Geom import Geom_BSplineCurve
from OCP.TColgp import TColgp_Array1OfPnt
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal

from UI.model.curve_spans import make_curve_edge

from UI.model.parallel_sweep_native import BezierSpan, _convert_edge
from UI.model.sketch_spline_elliptic_closest import nearest_spline_on_elliptic_face


def _face(*holes):
    outer = cad.Wire([cad.Edge.make_ellipse(12., 8.)])
    return cad.Face(outer, list(holes))


def _circle(x, y, radius):
    return cad.Wire.make_circle(radius, cad.Plane((x, y, 0.)))


def _spline(points, weights):
    return BezierSpan(tuple(cad.Vector(*point) for point in points), tuple(weights)).edge()


def _two_spans():
    poles = TColgp_Array1OfPnt(1, 5)
    weights = TColStd_Array1OfReal(1, 5)
    for i, (x, y, z, weight) in enumerate((
        (-8., 2., 2., 1.), (-4., 3., 1., .8), (0., 2., 3., 1.),
        (4., 1., -2., .9), (8., 2., 3., 1.),
    ), 1):
        poles.SetValue(i, cad.Vector(x, y, z).to_pnt())
        weights.SetValue(i, weight)
    knots = TColStd_Array1OfReal(1, 3)
    multiplicities = TColStd_Array1OfInteger(1, 3)
    for i, (value, multiplicity) in enumerate(((0., 3), (.3, 2), (1., 3)), 1):
        knots.SetValue(i, value)
        multiplicities.SetValue(i, multiplicity)
    return make_curve_edge(Geom_BSplineCurve(poles, weights, knots, multiplicities, 2))


class EllipticSplineClosestTest(TestCase):
    def assertNativeFeet(self, source, face, projected):
        originals = _convert_edge(source)
        self.assertEqual(len(projected.edges), len(originals))
        for original, (_, result) in zip(originals, projected.edges, strict=True):
            self.assertEqual(result.geom_type, cad.GeomType.BEZIER)
            self.assertEqual(len(_convert_edge(result)), 1)
            native, = _convert_edge(result)
            np.testing.assert_allclose(native.weights, original.weights, rtol=2.e-13)
            for before, after in zip(original.poles, native.poles, strict=True):
                expected = before - face.normal_at() * ((before - face.center()).dot(face.normal_at()))
                self.assertLess((expected - after).length, 2.e-8)
            for station in (.0, .13, .39, .66, .84, 1.):
                foot = result.position_at(station)
                self.assertLess(face.distance_to(cad.Vertex(*foot)), 2.e-8)

    def test_control_hull_enters_opening_but_rational_curve_is_proved_clear(self):
        face = _face(_circle(0., 0., 1.), _circle(5., -2., .7))
        source = _spline([(-7., 2.4, 3.), (0., 0., -1.), (7., 2.4, 5.)], [1., .35, 1.])
        self.assertGreater(face.distance_to(cad.Vertex(0., 0., 0.)), .9)
        result = nearest_spline_on_elliptic_face(source, face)
        self.assertNativeFeet(source, face, result)
        reverse = nearest_spline_on_elliptic_face(source.reversed(), face)
        self.assertNativeFeet(source.reversed(), face, reverse)
        self.assertLess((reverse.edges[0][1].position_at(0.) - result.edges[0][1].position_at(1.)).length, 1.e-8)

    def test_tiny_real_cut_not_hidden_by_clear_endpoints_or_coarse_samples(self):
        # Linear XY motion only enters the eccentric hole near 0.2713.
        face = _face(_circle(-2.7444, 0., 1.))
        source = _spline([(-6., .999999, 2.), (0., .999999, -2.), (6., .999999, 3.)], [1., 1., 1.])
        for station in (0., .25, .5, .75, 1.):
            p = source.position_at(station)
            self.assertLess(face.distance_to(cad.Vertex(p.X, p.Y, 0.)), 1.e-8)
        with self.assertRaisesRegex(ValueError, 'enters an opening|too close'):
            nearest_spline_on_elliptic_face(source, face)

    def test_mixed_openings_and_rigid_placement(self):
        hole = cad.Wire([cad.Edge.make_ellipse(1.3, .7, cad.Plane((-4., -1., 0.)).rotated((0., 0., 31.)))])
        face = _face(hole, _circle(2., -2., 1.), _circle(5., -3., .55), _circle(7., -2., .5))
        source = _spline([(-8., 1., 7.), (-4., 4., -2.), (4., 2., 3.), (8., 1., 4.)], [1., .6, .9, .8])
        location = cad.Location((16., -25., 6.), (23., 47., 19.))
        placed_source, placed_face = source.moved(location), face.moved(location)
        self.assertNativeFeet(placed_source, placed_face, nearest_spline_on_elliptic_face(placed_source, placed_face))

    def test_outer_rim_exit_is_refused_even_when_both_projected_endpoints_fit(self):
        source = _spline([(-3., 6., 1.), (0., 16., 3.), (3., 6., 2.)], [1., 1., 1.])
        with self.assertRaisesRegex(ValueError, 'outer elliptical rim|too close'):
            nearest_spline_on_elliptic_face(source, _face())

    def test_projected_reverse_motion_fails_closed(self):
        source = _spline([(-2., 0., 0.), (6., 1., 3.), (-6., 1., 6.), (2., 0., 9.)], [1., 1., 1., 1.])
        with self.assertRaisesRegex(ValueError, 'increasing projected spline station'):
            nearest_spline_on_elliptic_face(source, _face())

    def test_native_interior_knot_and_both_directed_spans_are_preserved(self):
        face = _face(_circle(0., -.4, 1.))
        for source in (_two_spans(), _two_spans().reversed()):
            result = nearest_spline_on_elliptic_face(source, face)
            self.assertNativeFeet(source, face, result)
            self.assertEqual([name for name, _ in result.edges], ['section:1:1', 'section:1:2'])
            first, second = [edge for _, edge in result.edges]
            for joint in (first.position_at(1.), second.position_at(0.)):
                self.assertLess((joint - cad.Vector(0., 2., 0.)).length, 1.e-8)
