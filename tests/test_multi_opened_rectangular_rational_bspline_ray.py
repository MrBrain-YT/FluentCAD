"""Directed native B-spline intersection on a proper trim with more than two holes."""
from unittest import TestCase

import build123d as cad

from UI.model.sketch_rational_bspline_ray import (
    forward_multi_opened_rectangular_rational_bspline_point,forward_rational_bspline_point,
)
from test_multi_opened_rectangular_rational_bspline_projection import HOLES,design
from test_sketch_rational_bspline_point_projection import chart,face
from test_spline_projection_openings import with_openings
from test_opened_rectangular_rational_bspline_projection import BOUNDS


class MultiOpenedRectangularRationalBSplineRayTest(TestCase):
    def assert_hit(self, surface, support, uv, role, count):
        expected = cad.Vector(surface.Value(*uv).Coord())
        ray = cad.Vector(.09,-.13,-1).normalized()
        source = expected-ray*3.1
        hit = forward_multi_opened_rectangular_rational_bspline_point(
            source,ray*4.,support,expected_openings=count)
        self.assertEqual(hit.role,role)
        self.assertLess((hit.point-expected).length,2.e-8)
        self.assertAlmostEqual(hit.distance,3.1,places=8)
        for actual,coordinate in zip(hit.uv,uv,strict=True):
            self.assertAlmostEqual(actual,coordinate,places=8)

    def test_artificial_crossing_true_knot_and_trim_or_opening_walls_remain_distinct(self):
        for count in (3,4):
            surface,support = design(count)
            cases = (
                ((3.08,.7),'rational-bspline-ray-interior'),
                ((3.3,.7),'rational-bspline-ray-interior'),
                ((3.08,.35),'opening-u-max/opening-v-max'),
                ((2.25,.55),'u-min'),
                ((5.08,-.81),'opening-u-max'),
            )
            if count == 4:
                cases += (((2.89,2.25),'opening-v-max'),)
            for uv,role in cases:
                with self.subTest(count=count,uv=uv,role=role):
                    self.assert_hit(surface,-support,uv,role,count)

    def test_forward_ray_through_each_hole_or_outside_trim_never_snaps(self):
        surface,support = design()
        ray = cad.Vector(.08,.14,-1).normalized()
        misses = [((a+b)*.5,(c+d)*.5) for a,b,c,d in HOLES]
        misses.extend(((2.20,.55),(4.92,2.66)))
        for uv in misses:
            with self.subTest(uv=uv):
                expected = cad.Vector(surface.Value(*uv).Coord())
                self.assertGreater(support.distance_to(cad.Vertex(*expected)),.001)
                with self.assertRaisesRegex(ValueError,'no verified hit'):
                    forward_multi_opened_rectangular_rational_bspline_point(expected-ray*3.,ray,support)
        material = cad.Vector(surface.Value(3.08,.7).Coord())
        with self.assertRaisesRegex(ValueError,'no verified hit'):
            forward_multi_opened_rectangular_rational_bspline_point(material-ray*3.,-ray,support)

    def test_legacy_and_full_domains_retain_existing_limits_and_count_is_checked_before_proof(self):
        surface,support = design()
        point = cad.Vector(surface.Value(3.08,.7).Coord())
        source,direction = point+cad.Vector(0,0,2),(0.,0.,-1.)
        with self.assertRaisesRegex(ValueError,'does not allow that opening count'):
            forward_rational_bspline_point(source,direction,support,subtrim=True)
        with self.assertRaisesRegex(ValueError,'original weighted B-spline face|rectangular weighted B-spline subtrim'):
            forward_multi_opened_rectangular_rational_bspline_point(source,direction,with_openings(face(surface),HOLES))
        with self.assertRaisesRegex(ValueError,'reviewed number'):
            forward_multi_opened_rectangular_rational_bspline_point(source,direction,support,expected_openings=3)
        for invalid in (2,5,4.,'4',True):
            with self.subTest(count=invalid),self.assertRaisesRegex(ValueError,'reviewed count of three or four'):
                forward_multi_opened_rectangular_rational_bspline_point(
                    source,direction,support,expected_openings=invalid)

    def test_folded_transverse_map_is_not_promoted_to_a_valid_ray(self):
        surface = chart(folded=True)
        support = with_openings(face(surface,BOUNDS),HOLES)
        point = cad.Vector(surface.Value(2.7,.5).Coord())
        with self.assertRaisesRegex(ValueError,'single forward intersection'):
            forward_multi_opened_rectangular_rational_bspline_point(point-cad.Vector(8,0,0),(1,0,0),support)
