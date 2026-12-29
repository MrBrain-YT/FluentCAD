"""Separate native circular closest arcs follow authored, not support, order."""
from copy import deepcopy
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.sketch_intersection_groups import section_topology_record
from UI.model.sketch_spline_elliptic_multi_rim import (
    elliptic_spline_multiple_rims_projection, valid_elliptic_spline_multi_rim_witness,
)
from test_sketch_spline_elliptic_closest import _circle, _face, _spline, _two_spans


class EllipticSplineMultiRimTest(TestCase):
    def assertMetricPath(self, source, face, group, roles, expected):
        arcs = {}
        edges = [edge for _, edge in group.edges]
        for role, edge in zip(roles, edges, strict=True):
            if role == 'projected':
                self.assertEqual(edge.geom_type, cad.GeomType.BEZIER)
            else:
                self.assertNotIn(role, arcs)
                self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
                native = BRepAdaptor_Curve(edge.wrapped).Circle()
                location, radius = expected[role]
                self.assertLess((cad.Vector(native.Location().Coord()) - cad.Vector(location)).length, 1.e-8)
                self.assertAlmostEqual(native.Radius(), radius, places=8)
                arcs[role] = edge
        self.assertEqual(set(arcs), expected.keys())
        for fraction in np.linspace(0., 1., 51):
            vertex = cad.Vertex(*source.position_at(float(fraction)))
            self.assertAlmostEqual(min(edge.distance_to(vertex) for edge in edges), face.distance_to(vertex), places=6)

    def test_two_circles_on_same_span_follow_authored_order_in_both_directions(self):
        face = _face(_circle(-3.8, 0., 1.35), _circle(3.6, -.1, 1.45), _circle(7.2, -3., .7))
        source = _spline([(-8., .7, 4.), (0., .9, 1.), (8., .7, 3.)], [1., .96, 1.])
        expected = {'opening:1': ((-3.8, 0., 0.), 1.35), 'opening:2': ((3.6, -.1, 0.), 1.45)}
        for reverse, curve in enumerate((source, source.reversed())):
            group, roles, witness = elliptic_spline_multiple_rims_projection(curve, face)
            order = (2, 1) if reverse else (1, 2)
            self.assertEqual(roles, ['projected', f'opening:{order[0]}', 'projected', f'opening:{order[1]}', 'projected'])
            self.assertEqual(witness['visits'], [[index, 1, 1] for index in order])
            self.assertMetricPath(curve, face, group, roles, expected)

    def test_one_arc_across_knot_and_another_on_its_exit_span(self):
        face = _face(_circle(0., 1.05, 1.65), _circle(4.8, .7, 1.35))
        source = _two_spans()
        group, roles, witness = elliptic_spline_multiple_rims_projection(source, face)
        self.assertEqual(witness['visits'], [[1, 1, 2], [2, 2, 2]])
        self.assertEqual(roles, ['projected', 'opening:1', 'projected', 'opening:2', 'projected'])
        self.assertMetricPath(source, face, group, roles,
                              {'opening:1': ((0., 1.05, 0.), 1.65), 'opening:2': ((4.8, .7, 0.), 1.35)})
        arc = group.edges[1][1]
        self.assertLess(arc.distance_to(cad.Vertex(0., 2.7, 0.)), 1.e-8)

    def test_third_elliptical_cut_or_circular_touch_does_not_fake_verified_coverage(self):
        source = _spline([(-8., .5, 4.), (0., .5, 1.), (8., .5, 3.)], [1., 1., 1.])
        circles = (_circle(-4., 0., 1.3), _circle(4., 0., 1.3))
        ellipse = cad.Wire([cad.Edge.make_ellipse(1.1, .55, cad.Plane((0., .25, 0.)))])
        with self.assertRaisesRegex(ValueError, 'enters an opening|too close'):
            elliptic_spline_multiple_rims_projection(source, _face(*circles, ellipse))
        with self.assertRaisesRegex(ValueError, 'could not certify|Could not certify'):
            elliptic_spline_multiple_rims_projection(source, _face(*circles, _circle(0., 0., .5)))

    def test_shortened_support_to_one_crossing_does_not_return_a_multiple_rim_result(self):
        curve = _spline([(-8., .75, 4.), (0., .75, 1.), (8., .75, 3.)], [1., 1., 1.])
        with self.assertRaisesRegex(ValueError, 'at least two'):
            elliptic_spline_multiple_rims_projection(curve, _face(_circle(-4., 0., 1.2)))

    def test_witness_requires_distinct_owner_order_and_original_donor_spans(self):
        source = _two_spans()
        face = _face(_circle(0., 1.05, 1.65), _circle(4.8, .7, 1.35))
        result, roles, witness = elliptic_spline_multiple_rims_projection(source, face)
        topology = section_topology_record(result.topology)
        self.assertTrue(valid_elliptic_spline_multi_rim_witness(topology, witness, roles))
        for visits in ([[1, 1, 2], [1, 2, 2]], [[1, 1, 2], [2, 1, 1]], [[True, 1, 2], [2, 2, 2]],
                       [[1, 1, 1], [2, 2, 2]], [[1, 1, 2], [2, 2, 3]]):
            with self.subTest(visits=visits):
                forged = dict(witness, visits=visits)
                self.assertFalse(valid_elliptic_spline_multi_rim_witness(topology, forged, roles))
        mislabeled = deepcopy(roles)
        mislabeled[1], mislabeled[3] = mislabeled[3], mislabeled[1]
        self.assertFalse(valid_elliptic_spline_multi_rim_witness(topology, witness, mislabeled))
