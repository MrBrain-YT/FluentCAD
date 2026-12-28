"""Nearest feet on a proper native weighted trim with three or four holes."""
from unittest import TestCase

import build123d as cad

from UI.model.sketch_rational_bspline_point_projection import (
    closest_multi_opened_rational_bspline_point,
    closest_multi_opened_rectangular_rational_bspline_point,
    closest_opened_rectangular_rational_bspline_point,
    multi_opened_rectangular_rational_bspline_point_domain,
)
from test_opened_rectangular_rational_bspline_projection import BOUNDS,HOLES as EXISTING_HOLES
from test_sketch_rational_bspline_point_projection import chart,face,normal_query
from test_spline_projection_openings import with_openings


HOLES = (*EXISTING_HOLES,(4.72,5.08,-1.15,-.55),(2.62,3.22,1.95,2.25))


def design(count=4):
    surface = chart()
    return surface,with_openings(face(surface,BOUNDS),tuple(reversed(HOLES[:count])))


class MultiOpenedRectangularRationalBSplineProjectionTest(TestCase):
    def test_artificial_cell_seams_do_not_invent_trim_walls_or_native_knots(self):
        for count in (3,4):
            surface,support = design(count)
            chosen,bounds,holes = multi_opened_rectangular_rational_bspline_point_domain(support)
            self.assertEqual(bounds,BOUNDS)
            self.assertEqual(holes,tuple(sorted(HOLES[:count])))
            self.assertEqual(chosen.UDegree(),surface.UDegree())
            self.assertEqual(chosen.NbUKnots(),surface.NbUKnots())
            for uv,role in (
                ((3.08,.7),'trimmed-rational-bspline-interior'),
                ((3.3,.7),'u-knot'),
                ((3.08,.35),'opening-u-max/opening-v-max'),
            ):
                with self.subTest(count=count,uv=uv):
                    expected = cad.Vector(surface.Value(*uv).Coord())
                    foot = closest_multi_opened_rectangular_rational_bspline_point(expected,support)
                    self.assertLess((foot.point-expected).length,2.e-8)
                    self.assertEqual(foot.role,role)
                    for a,b in zip(foot.uv,uv,strict=True):
                        self.assertAlmostEqual(a,b,places=9)

    def test_each_of_four_real_holes_and_both_outer_sides_accept_metric_feet(self):
        surface,support = design()
        # Query inside the removed UV region near just one real wall.
        for uv,axis,bound,role in (
            ((3.06,-.12),0,3.08,'opening-u-max'),((3.67,1.24),0,3.65,'opening-u-min'),
            ((5.06,-.81),0,5.08,'opening-u-max'),((2.89,2.22),1,2.25,'opening-v-max'),
            ((2.20,.55),0,2.25,'u-min'),((4.92,2.66),1,2.6,'v-max'),
        ):
            with self.subTest(uv=uv):
                _,source = normal_query(surface,uv,.24)
                foot = closest_multi_opened_rectangular_rational_bspline_point(source,-support)
                self.assertEqual(foot.uv[axis],bound)
                self.assertEqual(foot.role,role)
                query = cad.Vertex(*source)
                self.assertLess(support.distance_to(cad.Vertex(*foot.point)),2.e-7)
                self.assertAlmostEqual((foot.point-source).length,support.distance_to(query),places=7)

    def test_distinct_equal_feet_across_a_crease_are_not_deduplicated(self):
        surface = chart(folded=True)
        support = with_openings(face(surface,BOUNDS),HOLES)
        left = cad.Vector(surface.Value(2.65,.5).Coord())
        right = cad.Vector(surface.Value(4.65,.5).Coord())
        self.assertAlmostEqual(left.X,-right.X,places=10)
        self.assertAlmostEqual(left.Z,right.Z,places=10)
        with self.assertRaisesRegex(ValueError,'across the weighted B-spline knot spans'):
            closest_multi_opened_rectangular_rational_bspline_point(cad.Vector(0.,left.Y,4.),support)
        for sign in (-1.,1.):
            source = cad.Vector(sign*.35,left.Y,4.)
            foot = closest_multi_opened_rectangular_rational_bspline_point(source,support)
            self.assertGreater(sign*foot.point.X,1.5)
            self.assertAlmostEqual((source-foot.point).length,support.distance_to(cad.Vertex(*source)),places=7)

    def test_narrow_scope_never_relabels_complete_or_legacy_subtrims(self):
        surface,support = design()
        query = cad.Vector(surface.Value(3.08,.7).Coord())
        with self.assertRaisesRegex(ValueError,'one or two'):
            closest_opened_rectangular_rational_bspline_point(query,support)
        with self.assertRaisesRegex(ValueError,'complete weighted'):
            closest_multi_opened_rational_bspline_point(query,support)
        full = with_openings(face(surface),HOLES)
        with self.assertRaisesRegex(ValueError,'rectangular weighted B-spline subtrim'):
            closest_multi_opened_rectangular_rational_bspline_point(query,full)
        fifth = (4.72,5.08,1.92,2.30)
        for openings in (HOLES[:2],(*HOLES,fifth)):
            with self.subTest(count=len(openings)),self.assertRaisesRegex(ValueError,'three or four'):
                admissible = with_openings(face(surface,BOUNDS),openings)
                multi_opened_rectangular_rational_bspline_point_domain(admissible)
