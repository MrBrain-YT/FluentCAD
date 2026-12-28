"""Finite line pcurves clip real rational knot cells and their metrics."""
from unittest import TestCase

import build123d as cad
from OCP.gp import gp_Pnt, gp_Vec

from UI.model.sketch_chamfered_bspline_point_projection import (
    closest_chamfered_rational_bspline_point as closest,
)
from UI.model.sketch_rational_bspline_point_projection import (
    closest_rational_bspline_point, closest_rectangular_rational_bspline_point,
)
from test_exact_spline_spline_outer_chamfer import polygonal_face
from test_sketch_rational_bspline_point_projection import chart, face, normal_query
from test_spline_projection_openings import with_openings


FULL = ((2., -2.), (6., -2.), (6., 1.), (3., 3.), (2., 3.))
TRIMMED = ((2.18, -1.5), (5.82, -1.5), (5.82, .8), (2.9, 2.7), (2.18, 2.7))


def bevel_query(surface, a, b, t):
    uv = tuple(x+t*(y-x) for x, y in zip(a, b, strict=True))
    position, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
    surface.D1(*uv, position, du, dv)
    u, v = cad.Vector(du.Coord()), cad.Vector(dv.Coord())
    normal = u.cross(v).normalized()
    tangent = (u*(b[0]-a[0])+v*(b[1]-a[1])).normalized()
    outward = tangent.cross(normal).normalized()
    point = cad.Vector(position.Coord())
    return uv, point, point + .24*outward + .06*normal


class ChamferedRationalBSplinePointTest(TestCase):
    def assert_foot(self, target, query, expected, uv):
        foot = closest(query, target)
        self.assertLess((foot.point-expected).length, 2.e-8)
        self.assertAlmostEqual(target.distance_to(cad.Vertex(*query)), (query-foot.point).length, places=7)
        for actual, wanted in zip(foot.uv, uv, strict=True):
            self.assertAlmostEqual(actual, wanted, places=8)
        return foot

    def test_removed_corner_uses_finite_bevel_not_rectangle_interior(self):
        surface = chart()
        for polygon in (FULL, TRIMMED):
            target = polygonal_face(surface, polygon)
            for station in (.37, .98):
                with self.subTest(polygon=polygon, station=station):
                    uv, expected, query = bevel_query(surface, *polygon[2:4], station)
                    foot = self.assert_foot(target, query, expected, uv)
                    self.assertEqual(foot.role, 'outer-chamfer')
                    untrimmed = closest_rational_bspline_point(query, face(surface))
                    self.assertGreater((untrimmed.point-foot.point).length, .025)

    def test_material_interior_does_not_snap_to_diagonal(self):
        surface = chart()
        target = polygonal_face(surface, TRIMMED)
        for uv in ((2.4, -.35), (4.8, .26)):
            expected, query = normal_query(surface, uv, .23)
            self.assertEqual(self.assert_foot(target, query, expected, uv).role,
                             'chamfered-rational-bspline-interior')

    def test_lower_corner_cut_can_remove_an_entire_knot_cell(self):
        surface = chart()
        surface.InsertVKnot(-.8, 1, 1.e-12, True)
        lower = ((4.7, -2.), (6., -2.), (6., 3.), (2., 3.), (2., 1.))
        target = polygonal_face(surface, lower)
        uv, expected, query = bevel_query(surface,lower[-1],lower[0],.72)
        self.assertEqual(self.assert_foot(target, query, expected, uv).role,'outer-chamfer')
        for uv in ((2.5, 1.8), (5.4, -1.5)):
            expected, query = normal_query(surface, uv, .13)
            self.assertEqual(self.assert_foot(target, query, expected, uv).role,
                             'chamfered-rational-bspline-interior')

    def test_bevel_endpoint_does_not_extend_to_infinite_diagonal(self):
        surface = chart()
        target = polygonal_face(surface, TRIMMED)
        uv, expected, query = bevel_query(surface, *TRIMMED[2:4], 0.)
        # Increase U so the query lies beyond the segment's right endpoint.
        query += cad.Vector(.45, 0., 0.)
        foot = self.assert_foot(target, query, expected, uv)
        self.assertEqual(foot.role, 'u-max/outer-chamfer')

    def test_same_diagonal_foot_on_native_knot_is_not_a_distinct_tie(self):
        surface = chart()
        u = 3.3
        v = 1.+(u-6.)*(3.-1.)/(3.-6.)
        expected = cad.Vector(surface.Value(u, v).Coord())
        target = polygonal_face(surface, FULL)
        for oriented in (target, -target):
            self.assertEqual(self.assert_foot(oriented, expected, expected, (u, v)).role,
                             'outer-chamfer')

    def test_does_not_relax_legacy_rectangular_modes(self):
        surface = chart()
        target = polygonal_face(surface, TRIMMED)
        with self.assertRaises(ValueError):
            closest_rectangular_rational_bspline_point(cad.Vector(0., 1., 1.), target)
        with self.assertRaises(ValueError):
            closest(cad.Vector(0., 1., 1.), face(surface))

    def test_folded_distinct_equidistant_feet_are_refused(self):
        surface = chart(folded=True)
        target = polygonal_face(surface, FULL)
        left = cad.Vector(surface.Value(2.65, .5).Coord())
        with self.assertRaisesRegex(ValueError, 'Could not certify one closest point'):
            closest(cad.Vector(0., left.Y, 4.), target)

    def test_rejects_non_native_trim_classes_and_inner_opening(self):
        surface = chart()
        triangular = polygonal_face(surface, ((2., -2.), (6., -2.), (2., 3.)))
        six = polygonal_face(surface, ((2., -1.), (2.5, -2.), (6., -2.), (6., 1.), (3., 3.), (2., 3.)))
        opened = with_openings(polygonal_face(surface, FULL), ((2.4, 2.7, -.8, -.3),))
        unweighted = polygonal_face(chart(weighted=False), FULL)
        for target in (triangular, six, opened, unweighted):
            with self.subTest(boundary_count=len(target.outer_wire().edges())):
                with self.assertRaisesRegex(ValueError, 'one native chamfer and no inner openings'):
                    closest(cad.Vector(0., 1., 1.), target)
