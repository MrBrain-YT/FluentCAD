"""Two disjoint native UV openings are certified without merging or filling either."""
from unittest import TestCase

import build123d as cad

from UI.model.sketch_rational_bspline_point_projection import (
    closest_double_opened_rational_bspline_point, closest_opened_rational_bspline_point,
    double_opened_rational_bspline_point_domain,
)
from test_sketch_rational_bspline_point_projection import chart, face, normal_query
from test_spline_projection_openings import with_openings


def design():
    surface = chart()
    holes = ((2.45, 3.1, -.4, .9), (3.7, 4.8, .85, 2.1))
    return surface, with_openings(face(surface), holes), holes


class DoubleOpenedRationalBSplinePointTest(TestCase):
    def test_nearest_native_wall_is_witnessed_separately_for_each_opening(self):
        surface, opened, holes = design()
        for uv, u, role in (((3.07, .14), holes[0][1], 'opening-u-max'),
                            ((3.72, 1.32), holes[1][0], 'opening-u-min')):
            with self.subTest(uv=uv):
                _, source = normal_query(surface, uv, .27)
                hit = closest_double_opened_rational_bspline_point(source, opened)
                self.assertEqual(hit.uv[0], u)
                self.assertEqual(hit.role, role)
                self.assertAlmostEqual((hit.point-source).length, opened.distance_to(cad.Vertex(*source)), places=8)

    def test_material_between_holes_is_not_removed_by_the_combined_bounding_box(self):
        surface, opened, holes = design()
        uv = (3.42, .875)
        expected, source = normal_query(surface, uv, .31)
        found = closest_double_opened_rational_bspline_point(source, opened)
        self.assertEqual(found.role, 'rational-bspline-interior')
        self.assertLess((found.point-expected).length, 2.e-8)
        _, _, certified_holes = double_opened_rational_bspline_point_domain(opened)
        for actual, wanted in zip(certified_holes, holes, strict=True):
            for observed, value in zip(actual, wanted, strict=True):
                self.assertAlmostEqual(observed, value, places=11)
        with self.assertRaisesRegex(ValueError, 'one rectangular'):
            closest_opened_rational_bspline_point(source, opened)

    def test_coincident_grid_stations_from_disjoint_holes_do_not_create_slivers(self):
        surface = chart()
        a, b = (2.48, 3.05, -.2, 1.2), (3.75, 4.8, -.2, 1.2)
        opened = with_openings(face(surface), (b, a))
        for side in (opened, -opened):
            expected = cad.Vector(surface.Value(3.05, 1.2).Coord())
            found = closest_double_opened_rational_bspline_point(expected, side)
            self.assertEqual(found.role, 'opening-u-max/opening-v-max')
            self.assertLess((found.point-expected).length, 2.e-8)

    def test_one_hole_and_three_holes_do_not_use_the_two_hole_solver(self):
        surface = chart()
        whole = face(surface)
        holes = ((2.4, 2.9, -.2, .9), (3.25, 3.6, .4, 1.4), (4.4, 4.9, -.5, .5))
        _, query = normal_query(surface, (4.6, .6), .21)
        for bounds in (holes[:1], holes):
            with self.subTest(opening_count=len(bounds)), self.assertRaisesRegex(ValueError, 'two disjoint'):
                closest_double_opened_rational_bspline_point(query, with_openings(whole, bounds))
