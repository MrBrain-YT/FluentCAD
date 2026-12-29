"""Exact native nearest locus across one circular opening of an ellipse."""
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.sketch_spline_elliptic_circular_rim import elliptic_spline_with_circular_rim
from test_sketch_spline_elliptic_closest import _circle, _face, _spline, _two_spans


class EllipticSplineCircularRimTest(TestCase):
    def assertMetricImage(self, source, face, result, rim_center, radius):
        edges = [edge for _, edge in result.edges]
        rim, = [edge for edge in edges if edge.geom_type == cad.GeomType.CIRCLE]
        native = BRepAdaptor_Curve(rim.wrapped).Circle()
        self.assertAlmostEqual(native.Radius(), radius, places=8)
        self.assertLess((cad.Vector(*native.Location().Coord()) - cad.Vector(rim_center)).length, 1.e-8)
        for t in np.linspace(0., 1., 39):
            vertex = cad.Vertex(*source.position_at(float(t)))
            self.assertAlmostEqual(min(edge.distance_to(vertex) for edge in edges), face.distance_to(vertex), places=6)
        for edge in edges:
            for t in (0., .2, .5, .82, 1.):
                self.assertLess(face.distance_to(cad.Vertex(*edge.position_at(t))), 1.e-7)

    def test_circle_rim_is_native_with_exact_nearest_feet_and_both_authored_directions(self):
        face = _face(_circle(-2., 0., 1.6), _circle(4., -3., .8))
        source = _spline([(-7., .75, 4.), (-2., .9, 2.), (6., .75, 3.)], [1., .9, 1.])
        for curve in (source, source.reversed()):
            result, roles = elliptic_spline_with_circular_rim(curve, face)
            self.assertEqual(roles, ('projected', 'opening:1', 'projected'))
            self.assertEqual(result.topology, ((False, ('BEZIER', 'CIRCLE', 'BEZIER')),))
            self.assertMetricImage(curve, face, result, (-2., 0., 0.), 1.6)
            first, last = result.edges[0][1].position_at(0.), result.edges[-1][1].position_at(1.)
            self.assertGreater((last.X - first.X) * (curve.position_at(1.).X - curve.position_at(0.).X), 0.)

    def test_second_opening_owns_exact_arc_under_rigid_placement(self):
        hole = cad.Wire([cad.Edge.make_ellipse(1.3, .7, cad.Plane((-5., -2., 0.)).rotated((0., 0., 31.)))])
        face = _face(hole, _circle(1., 0., 1.9))
        curve = _spline([(-7., 1.2, 4.), (.5, .9, 1.), (7., 1.1, 3.)], [1., 1.2, 1.])
        pose = cad.Location((16., -25., 6.), (23., 47., 19.))
        placed, placed_face = curve.moved(pose), face.moved(pose)
        result, roles = elliptic_spline_with_circular_rim(placed, placed_face)
        self.assertEqual(roles, ('projected', 'opening:2', 'projected'))
        center = cad.Vertex(1., 0., 0.).moved(pose).center()
        self.assertMetricImage(placed, placed_face, result, center, 1.9)

    def test_center_contact_and_a_second_distinct_crossing_are_refused(self):
        center = _spline([(-7., 0., 4.), (0., 0., 1.), (7., 0., 3.)], [1., 1., 1.])
        with self.assertRaisesRegex(ValueError, 'directed circular rim|too close'):
            elliptic_spline_with_circular_rim(center, _face(_circle(0., 0., 1.3)))
        above = _spline([(-8., .5, 4.), (0., .5, 1.), (8., .5, 3.)], [1., 1., 1.])
        with self.assertRaisesRegex(ValueError, 'one crossed'):
            elliptic_spline_with_circular_rim(above, _face(_circle(-4., 0., 1.3), _circle(4., 0., 1.3)))
        with self.assertRaisesRegex(ValueError, 'directed circular rim'):
            elliptic_spline_with_circular_rim(above, _face(_circle(0., 0., .5)))

    def test_non_crossing_native_span_retained_beside_active_span(self):
        face = _face(_circle(-4., 1.65, 1.35), _circle(5., -2., .8))
        source = _two_spans()
        result, roles = elliptic_spline_with_circular_rim(source, face)
        self.assertEqual(roles, ('projected', 'opening:1', 'projected', 'projected'))
        self.assertMetricImage(source, face, result, (-4., 1.65, 0.), 1.35)
        joint = cad.Vector(0., 2., 0.)
        for actual in (result.edges[-2][1].position_at(1.), result.edges[-1][1].position_at(0.)):
            self.assertLess((actual - joint).length, 1.e-8)
