"""Forward direction is geometric, not nearest-point snapping across a hole."""
from unittest import TestCase

import build123d as cad

from UI.model.sketch_rational_bspline_ray import forward_rational_bspline_point
from test_opened_rectangular_rational_bspline_projection import design as trim_design
from test_sketch_rational_bspline_point_projection import chart,face,normal_query


class RationalBSplineRayTest(TestCase):
    def assert_world(self,a,b):
        self.assertLess((cad.Vector(a)-cad.Vector(b)).length,2.e-8)

    def test_oblique_ray_on_both_knot_cells_and_seam_reports_same_exact_native_station(self):
        chart_=chart()
        sheet=face(chart_)
        direction=cad.Vector(.18,-.12,-1).normalized()
        for uv in ((2.7,-.3),(3.3,.67),(4.4,1.4)):
            with self.subTest(uv=uv):
                expected=cad.Vector(chart_.Value(*uv).Coord())
                start=expected-direction*4.
                for support in (sheet,-sheet):
                    hit=forward_rational_bspline_point(start,direction*5.,support)
                    self.assert_world(hit.point,expected)
                    self.assertAlmostEqual(hit.distance,4.,places=9)
                    self.assertAlmostEqual(hit.uv[0],uv[0],places=9)
                    self.assertAlmostEqual(hit.uv[1],uv[1],places=9)

    def test_trimmed_openings_miss_without_snapping_but_the_retained_wall_can_be_hit(self):
        surface,sheet=trim_design()
        for uv in ((2.19,.66),(2.8,-.24),(4.,1.2)):
            with self.subTest(uv=uv):
                expected=cad.Vector(surface.Value(*uv).Coord())
                self.assertGreater(sheet.distance_to(cad.Vertex(*expected)),.001)
                with self.assertRaisesRegex(ValueError,'no verified hit'):
                    forward_rational_bspline_point(expected+cad.Vector(0,0,2),(0,0,-1),sheet,subtrim=True)
        for uv,role in (((2.25,.66),'u-min'),((3.08,-.12),'opening-u-max'),((3.65,1.24),'opening-u-min')):
            expected=cad.Vector(surface.Value(*uv).Coord())
            foot=forward_rational_bspline_point(expected+cad.Vector(0,0,2),(0,0,-1),sheet,subtrim=True)
            self.assert_world(foot.point,expected)
            self.assertEqual(foot.role,role)

    def test_backwards_and_folded_transverse_maps_are_not_promoted_to_valid_hits(self):
        surface=chart()
        point,_=normal_query(surface,(2.7,.2),0.)
        with self.assertRaisesRegex(ValueError,'no verified hit'):
            forward_rational_bspline_point(point+cad.Vector(0,0,3),(0,0,1),face(surface))
        folded=chart(folded=True)
        folded_face=face(folded)
        point=cad.Vector(folded.Value(2.7,.2).Coord())
        with self.assertRaisesRegex(ValueError,'single forward intersection'):
            forward_rational_bspline_point(point-cad.Vector(8,0,0),(1,0,0),folded_face)
        for direction in ((0,0,0),(float('inf'),0,1),(1,0)):
            with self.subTest(direction=direction),self.assertRaisesRegex(ValueError,'finite nonzero'):
                forward_rational_bspline_point(point,direction,face(surface))
