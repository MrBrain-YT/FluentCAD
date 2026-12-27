"""Open conic authoring intervals bound exact finite sketch intersections."""
import math
from unittest import TestCase

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.exact_open_conic_sketch_section import (
    exact_open_conic_sketch_intersection, exact_open_conic_sketch_rails, is_open_conic_line_pair,
)


XY = (0., 0., 1.)
XZ = (0., 1., 0.)


def inclined(low, high):
    return cad.Edge.make_line((low, 2., 8.+.5*low), (high, 2., 8.+.5*high))


def parallel(x):
    return cad.Edge.make_line((x, 2., 4.), (x, 2., 9.))


def circle(first, last):
    return cad.Edge.make_circle(3., start_angle=first, end_angle=last)


class ExactOpenConicSketchSectionTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((cad.Vector(actual)-cad.Vector(expected)).length, 1.e-7)

    def test_long_open_circle_clips_two_exact_ellipses_without_closing_its_trim(self):
        source = circle(12., 345.)
        boundary = inclined(-1., 1.)
        self.assertTrue(is_open_conic_line_pair(source, boundary))
        self.assertFalse(is_open_conic_line_pair(cad.Edge.make_circle(3.), boundary))
        result = exact_open_conic_sketch_intersection(source, XY, boundary, XZ)
        self.assertEqual(len(result), 2)
        sides = set()
        for edge in result:
            self.assertEqual(edge.geom_type, cad.GeomType.ELLIPSE)
            self.assertFalse(edge.is_closed)
            ys = [edge.position_at(t).Y for t in (0., 1.)]
            sides.add(math.copysign(1., ys[0]))
            ends = sorted(edge.position_at(t).X for t in (0., 1.))
            self.assertAlmostEqual(ends[0], -1., places=8)
            self.assertAlmostEqual(ends[1], 1., places=8)
            for t in (0., .13, .4, .76, 1.):
                x,y,z = edge.position_at(t)
                self.assertAlmostEqual(x*x+y*y, 9., places=8)
                self.assertAlmostEqual(z, 8.+.5*x, places=8)
        self.assertEqual(sides, {-1., 1.})

    def test_reversed_arc_keeps_actual_endpoints_when_not_clipped(self):
        source = cad.Edge.make_ellipse(5., 2., start_angle=35., end_angle=218.).reversed()
        boundary = inclined(-6., 6.)
        (edge,) = exact_open_conic_sketch_intersection(boundary, XZ, source, XY)
        self.assertEqual(edge.geom_type, cad.GeomType.ELLIPSE)
        for t in (0., .21, 1.):
            if t == .21:
                # Compare directed native angular progress, not normalized length.
                a, b = BRepAdaptor_Curve(source.wrapped), BRepAdaptor_Curve(edge.wrapped)
                q = cad.Vector(a.Value(a.LastParameter()-t*(a.LastParameter()-a.FirstParameter())).Coord())
                p = cad.Vector(b.Value(b.FirstParameter()+t*(b.LastParameter()-b.FirstParameter())).Coord())
            else:
                p, q = edge.position_at(t), source.position_at(t)
            self.assert_point(p, (q.X, q.Y, 8.+.5*q.X))

    def test_one_or_two_rails_depend_on_authored_arc_not_the_complete_circle(self):
        boundary = parallel(1.)
        one = exact_open_conic_sketch_rails(circle(12., 115.), XY, boundary, XZ)
        both = exact_open_conic_sketch_rails(circle(12., 345.), XY, boundary, XZ)
        self.assertEqual(len(one), 1)
        self.assertEqual([r.role for r in both], ['increasing-crossing', 'decreasing-crossing'])
        self.assertEqual(one[0].role, 'increasing-crossing')
        self.assert_point(one[0].edge.position_at(0.), (1., math.sqrt(8.), 4.))
        self.assert_point(both[1].edge.position_at(1.), (1., -math.sqrt(8.), 9.))
        reversed_rails = exact_open_conic_sketch_rails(boundary, XZ, circle(12., 345.).reversed(), XY)
        self.assertEqual([r.role for r in reversed_rails], ['decreasing-crossing', 'increasing-crossing'])
        self.assert_point(reversed_rails[0].edge.position_at(0.), (1., -math.sqrt(8.), 4.))
        self.assertGreater(reversed_rails[0].source_parameter, reversed_rails[1].source_parameter)
        reversed_line = exact_open_conic_sketch_rails(circle(12., 345.), XY, boundary.reversed(), XZ)
        self.assertEqual([r.role for r in reversed_line], [r.role for r in both])
        self.assert_point(reversed_line[0].edge.position_at(0.), both[0].edge.position_at(1.))

    def test_unstable_endpoint_tangency_and_outside_trim_are_not_published_as_rails(self):
        endpoint = math.degrees(math.acos(1./3.))
        for arc, boundary, message in (
            (circle(endpoint, 155.), parallel(1.), 'authored arc endpoint'),
            (circle(15., 45.), parallel(1.), 'one or two transverse'),
            (circle(40., 310.), parallel(-3.), 'no certified transverse'),
            (circle(12., 340.), inclined(-1., 1.), 'no longer define parallel'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                exact_open_conic_sketch_rails(arc, XY, boundary, XZ)


class DirectedOpenConicBoundaryTest(TestCase):
    def test_two_clips_have_opposite_boundary_roles_in_authored_order(self):
        from UI.model.exact_open_conic_sketch_section import ordered_open_conic_sketch_arcs

        upper, lower = ordered_open_conic_sketch_arcs(circle(12., 345.), XY, inclined(-1., 1.), XZ)
        self.assertEqual((upper.role, lower.role), ('line-end>line-start', 'line-start>line-end'))
        self.assertGreater(upper.edge.center().Y, 0.)
        self.assertLess(lower.edge.center().Y, 0.)
        self.assertLess(upper.source_parameter, lower.source_parameter)

    def test_uncut_keeps_both_authored_endpoints_and_coincident_boundary_is_refused(self):
        from UI.model.exact_open_conic_sketch_section import ordered_open_conic_sketch_arcs

        arc = circle(12., 150.)
        (whole,) = ordered_open_conic_sketch_arcs(arc, XY, inclined(-5., 5.), XZ)
        self.assertEqual(whole.role, 'arc-start>arc-end')
        with self.assertRaisesRegex(ValueError, 'ambiguous source or straight-boundary'):
            ordered_open_conic_sketch_arcs(arc, XY, inclined(-5., arc.position_at(0.).X), XZ)
