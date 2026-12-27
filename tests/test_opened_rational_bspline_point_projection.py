"""Nearest feet on weighted knot grids with one authored rectangular opening."""
from unittest import TestCase

import build123d as cad

from UI.model.sketch_rational_bspline_point_projection import (
    closest_opened_rational_bspline_point, closest_rational_bspline_point,
)
from test_sketch_rational_bspline_point_projection import chart, face, normal_query
from test_spline_projection_openings import with_openings


def design():
    surface = chart()
    hole = (2.8, 4.35, -.65, 1.2)
    whole = face(surface)
    opened = with_openings(whole, (hole,))
    return surface, whole, opened, hole


class OpenedRationalBSplinePointTest(TestCase):
    def test_true_hole_wall_wins_instead_of_nearer_removed_material(self):
        surface, whole, opened, hole = design()
        # Just inside the hole near its far-U edge, away from both corners.
        uncut, query = normal_query(surface, (4.3, .3), .29)
        observed = closest_rational_bspline_point(query, whole)
        self.assertLess((observed.point-uncut).length, 3.e-8)
        found = closest_opened_rational_bspline_point(query, opened)
        self.assertEqual(found.role, 'opening-u-max')
        self.assertEqual(found.uv[0], hole[1])
        self.assertGreater((found.point-uncut).length, .05)
        self.assertAlmostEqual((found.point-query).length, opened.distance_to(cad.Vertex(*query)), places=8)
        with self.assertRaisesRegex(ValueError, 'complete clamped'):
            closest_rational_bspline_point(query, opened)

    def test_grid_cut_outside_opening_is_not_a_new_model_boundary(self):
        surface, _, opened, hole = design()
        expected = cad.Vector(surface.Value(hole[1], -1.15).Coord())
        result = closest_opened_rational_bspline_point(expected, opened)
        self.assertEqual(result.role, 'rational-bspline-interior')
        self.assertLess((result.point-expected).length, 3.e-8)

    def test_authored_corner_keeps_both_boundary_roles_in_either_orientation(self):
        surface, _, opened, hole = design()
        station = (hole[1], hole[2])
        expected = cad.Vector(surface.Value(*station).Coord())
        for orientation in (opened, -opened):
            with self.subTest(reversed_face=orientation is not opened):
                found = closest_opened_rational_bspline_point(expected, orientation)
                self.assertEqual(found.uv, station)
                self.assertEqual(found.role, 'opening-u-max/opening-v-min')
                self.assertLess((found.point-expected).length, 2.e-8)

    def test_no_opening_and_two_openings_are_refused_in_this_mode(self):
        surface = chart()
        query = cad.Vector(1., 2., .4)
        whole = face(surface)
        multiple = with_openings(whole, ((2.4, 2.9, -.2, .9), (4.4, 4.9, -.5, .5)))
        for wrong in (whole, multiple):
            with self.subTest(wires=len(wrong.inner_wires())), self.assertRaisesRegex(ValueError, 'one rectangular'):
                closest_opened_rational_bspline_point(query, wrong)
