"""Nearest point with exact native knot seams, not fitted geometry."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BSplineSurface
from OCP.GeomConvert import GeomConvert_BSplineSurfaceToBezierSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal, TColStd_Array2OfReal
from OCP.gp import gp_Pnt, gp_Vec

from UI.model.sketch_rational_bspline_point_projection import (
    closest_rational_bspline_point, closest_rectangular_rational_bspline_point,
)
from test_spline_projection_openings import with_openings


def array(kind, sequence):
    output = kind(1, len(sequence))
    for position, value in enumerate(sequence, 1):
        output.SetValue(position, value)
    return output


def chart(*, folded=False, weighted=True):
    poles = TColgp_Array2OfPnt(1, 3, 1, 2)
    weights = TColStd_Array2OfReal(1, 3, 1, 2)
    for i, x in enumerate((-4., 0., 4.), 1):
        for j, y in enumerate((0., 6.), 1):
            z = abs(x)*(1.+y/120.) if folded else .05*x*(1.+y/15.)
            w = (1. if j == 1 else 1.3) if weighted else 1.
            poles.SetValue(i, j, gp_Pnt(x, y, z))
            weights.SetValue(i, j, w)
    return Geom_BSplineSurface(poles, weights,
                              array(TColStd_Array1OfReal, (2., 3.3, 6.)),
                              array(TColStd_Array1OfReal, (-2., 3.)),
                              array(TColStd_Array1OfInteger, (2, 1, 2)),
                              array(TColStd_Array1OfInteger, (2, 2)), 1, 1)


def face(surface, bounds=None):
    return cad.Face(BRepBuilderAPI_MakeFace(surface, *(bounds or surface.Bounds()), 1.e-8).Face())


def normal_query(surface, uv, height):
    point, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
    surface.D1(*uv, point, du, dv)
    position = cad.Vector(point.Coord())
    return position, position + cad.Vector(du.Coord()).cross(cad.Vector(dv.Coord())).normalized()*height


class RationalBSplinePointTest(TestCase):
    def test_each_cell_uses_its_original_nonunit_knot_coordinates(self):
        surface = chart()
        target = face(surface)
        for uv in ((2.7, -.3), (4.4, 1.4)):
            with self.subTest(uv=uv):
                expected, query = normal_query(surface, uv, .42)
                foot = closest_rational_bspline_point(query, target)
                self.assertEqual(foot.role, 'rational-bspline-interior')
                self.assertLess((foot.point-expected).length, 2.e-8)
                for observed, wanted in zip(foot.uv, uv, strict=True):
                    self.assertAlmostEqual(observed, wanted, places=8)

    def test_knot_foot_is_one_native_point_not_two_candidates(self):
        surface = chart()
        expected = cad.Vector(surface.Value(3.3, .41).Coord())
        foot = closest_rational_bspline_point(expected, face(surface))
        self.assertEqual(foot.role, 'u-knot')
        self.assertEqual(foot.uv[0], 3.3)
        self.assertAlmostEqual(foot.uv[1], .41, places=8)
        self.assertLess((foot.point-expected).length, 2.e-8)

    def test_equal_feet_on_two_distinct_branches_are_refused(self):
        surface = chart(folded=True)
        left = cad.Vector(surface.Value(2.65, .5).Coord())
        right = cad.Vector(surface.Value(4.65, .5).Coord())
        self.assertAlmostEqual(left.X, -right.X, places=10)
        self.assertAlmostEqual(left.Z, right.Z, places=10)
        with self.assertRaisesRegex(ValueError, 'across the weighted B-spline knot spans'):
            closest_rational_bspline_point(cad.Vector(0., left.Y, 4.), face(surface))

    def test_crossing_of_two_internal_knots_is_deduplicated_at_the_same_uv(self):
        surface = chart()
        surface.InsertVKnot(.25, 1, 1.e-12, True)
        station = (3.3, .25)
        expected = cad.Vector(surface.Value(*station).Coord())
        target = face(surface)
        for side in (target, -target):
            foot = closest_rational_bspline_point(expected, side)
            self.assertEqual(foot.uv, station)
            self.assertEqual(foot.role, 'u-knot/v-knot')
            self.assertLess((foot.point-expected).length, 2.e-8)

    def test_distinct_cell_tie_resolves_when_the_query_really_moves_to_one_side(self):
        surface = chart(folded=True)
        target = face(surface)
        for sign in (-1., 1.):
            query = cad.Vector(sign*.35, 2.4, 4.)
            foot = closest_rational_bspline_point(query, target)
            self.assertGreater(sign*foot.point.X, 1.5)
            self.assertAlmostEqual((query-foot.point).length, target.distance_to(cad.Vertex(*query)), places=8)

    def test_wrong_native_patch_order_cannot_be_used_as_a_certificate(self):
        surface = chart()
        decomposition = GeomConvert_BSplineSurfaceToBezierSurface(surface)
        bad_piece = (decomposition.Patch(2, 1), (2., 3.3, -2., 3.))
        with patch('UI.model.sketch_rational_bspline_point_projection._patches', return_value=(bad_piece,)):
            with self.assertRaisesRegex(ValueError, 'original native B-spline'):
                closest_rational_bspline_point(cad.Vector(-1., 3., 2.), face(surface))

    def test_trimmed_and_unweighted_targets_do_not_enter_the_full_native_mode(self):
        surface = chart()
        for target in (face(surface, (2.15, 5.65, -1.5, 2.65)), face(chart(weighted=False))):
            with self.subTest(target=target.geom_type), self.assertRaisesRegex(ValueError, 'complete clamped'):
                closest_rational_bspline_point(cad.Vector(0., 2., .3), target)


class TrimmedRationalBSplinePointTest(TestCase):
    def test_rectangular_clip_spans_both_native_knot_cells(self):
        surface = chart()
        target = face(surface, (2.4, 5.1, -1.2, 1.8))
        for uv in ((2.8, -.2), (4.5, 1.2)):
            with self.subTest(uv=uv):
                expected, query = normal_query(surface, uv, .33)
                foot = closest_rectangular_rational_bspline_point(query, target)
                self.assertEqual(foot.role, 'trimmed-rational-bspline-interior')
                self.assertLess((foot.point-expected).length, 2.e-8)
                for actual, wanted in zip(foot.uv, uv, strict=True):
                    self.assertAlmostEqual(actual, wanted, places=8)
        with self.assertRaisesRegex(ValueError, 'complete clamped'):
            closest_rational_bspline_point(query, target)

    def test_native_trim_edge_wins_over_the_closer_foot_outside_the_face(self):
        surface = chart()
        bounds = (2.65, 5.4, -1.15, 1.65)
        edge = (bounds[0], .5)
        point, du, dv = gp_Pnt(), gp_Vec(), gp_Vec()
        surface.D1(*edge, point, du, dv)
        expected = cad.Vector(point.Coord())
        along_u, along_v = cad.Vector(du.Coord()), cad.Vector(dv.Coord()).normalized()
        outward = -(along_u-along_v*along_v.dot(along_u)).normalized()
        query = expected+.54*outward+.29*along_u.cross(along_v).normalized()
        full = closest_rational_bspline_point(query, face(surface))
        self.assertLess(full.uv[0], bounds[0])
        foot = closest_rectangular_rational_bspline_point(query, face(surface, bounds))
        self.assertEqual(foot.role, 'u-min')
        self.assertEqual(foot.uv[0], bounds[0])
        self.assertAlmostEqual(foot.uv[1], edge[1], places=8)
        self.assertLess((foot.point-expected).length, 2.e-8)
        self.assertGreater((foot.point-full.point).length, .5)

    def test_a_native_knot_can_be_either_an_internal_seam_or_the_trim_boundary(self):
        surface = chart()
        expected = cad.Vector(surface.Value(3.3, .42).Coord())
        for bounds, role in (
                ((2.31, 5.5, -1., 2.), 'u-knot'),
                ((3.3, 5.5, -1., 2.), 'u-min'),
                ((2.31, 3.3, -1., 2.), 'u-max')):
            with self.subTest(role=role):
                foot = closest_rectangular_rational_bspline_point(expected, face(surface, bounds))
                self.assertEqual(foot.role, role)
                self.assertEqual(foot.uv[0], 3.3)
                self.assertLess((foot.point-expected).length, 2.e-8)

    def test_trim_can_exclude_an_entire_competing_branch_but_not_ignore_a_hole(self):
        surface = chart(folded=True)
        y = surface.Value(2.65, .5).Y()
        query = cad.Vector(0., y, 4.)
        with self.assertRaisesRegex(ValueError, 'across the weighted B-spline knot spans'):
            closest_rational_bspline_point(query, face(surface))
        bounds = (3.55, 5.7, -1.5, 2.5)
        trimmed = face(surface, bounds)
        foot = closest_rectangular_rational_bspline_point(query, trimmed)
        self.assertGreater(foot.point.X, 1.5)
        self.assertAlmostEqual((foot.point-query).length, trimmed.distance_to(cad.Vertex(*query)), places=8)
        opened = with_openings(trimmed, ((4., 4.3, .2, .5),))
        with self.assertRaisesRegex(ValueError, 'proper weighted B-spline subtrim'):
            closest_rectangular_rational_bspline_point(query, opened)
        with self.assertRaisesRegex(ValueError, 'proper weighted B-spline subtrim'):
            closest_rectangular_rational_bspline_point(query, face(surface))
