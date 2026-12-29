"""An inner circular rim replaces the part spanning an authored rational knot."""
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.sketch_spline_elliptic_knot_rim import elliptic_spline_knot_rim_projection
from test_sketch_spline_elliptic_closest import _circle, _face, _two_spans


class EllipticSplineKnotRimTest(TestCase):
    def test_arc_replaces_both_inside_halves_and_contains_exact_knot_foot(self):
        face = _face(_circle(-5., -2., .8), _circle(0., 1., 1.7))
        for source in (_two_spans(), _two_spans().reversed()):
            result, roles, witness = elliptic_spline_knot_rim_projection(source, face)
            self.assertEqual(roles, ['projected', 'opening:2', 'projected'])
            self.assertEqual(witness, {'degrees': [2, 2], 'openings': ['circle', 'circle'],
                                       'entry_span': 1, 'exit_span': 2, 'opening': 2})
            pieces = [edge for _, edge in result.edges]
            self.assertEqual([piece.geom_type.name for piece in pieces], ['BEZIER', 'CIRCLE', 'BEZIER'])
            native = BRepAdaptor_Curve(pieces[1].wrapped).Circle()
            self.assertAlmostEqual(native.Radius(), 1.7, places=8)
            self.assertLess(pieces[1].distance_to(cad.Vertex(0., 2.7, 0.)), 2.e-8)
            for t in np.linspace(0., 1., 43):
                vertex = cad.Vertex(*source.position_at(float(t)))
                self.assertAlmostEqual(min(piece.distance_to(vertex) for piece in pieces), face.distance_to(vertex), places=6)

    def test_knot_touch_and_knot_center_have_no_stable_inside_branch(self):
        source = _two_spans()
        for hole in (_circle(0., 1., 1.), _circle(0., 2., 1.3)):
            with self.subTest(hole=hole), self.assertRaises(ValueError):
                elliptic_spline_knot_rim_projection(source, _face(hole))

    def test_both_crossings_on_one_span_do_not_enter_knot_mode(self):
        source = _two_spans()
        face = _face(_circle(-4., 1.65, 1.35))
        with self.assertRaisesRegex(ValueError, 'original spline knot'):
            elliptic_spline_knot_rim_projection(source, face)

    def test_rigid_oblique_placement_preserves_circular_locus(self):
        pose = cad.Location((9., -3., 17.), (13., 23., 41.))
        face = _face(_circle(0., 1.1, 1.45)).moved(pose)
        source = _two_spans().moved(pose)
        result, _, _ = elliptic_spline_knot_rim_projection(source, face)
        circle = result.edges[1][1]
        expected = cad.Vertex(0., 2.55, 0.).moved(pose)
        self.assertLess(circle.distance_to(expected), 1.e-8)
        for t in (.23, .31, .42, .52, .64, .76):
            query = cad.Vertex(*source.position_at(t))
            self.assertAlmostEqual(min(edge.distance_to(query) for _, edge in result.edges), face.distance_to(query), places=7)
