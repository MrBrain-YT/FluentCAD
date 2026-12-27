"""Forward rays on weighted Bézier patches use the native frame and finite trim."""
from unittest import TestCase

import build123d as cad

from UI.model.sketch_rational_bezier_ray import forward_rational_bezier_point
from test_sketch_bezier_point_projection import curved_chart,make_face
from test_sketch_rational_bezier_point_projection import native_d1,weighted


class RationalBezierRayTest(TestCase):
    def assert_world(self,point,expected):
        self.assertLess((cad.Vector(point)-expected).length,2.e-8)

    def test_placed_oblique_surface_uses_true_metric_distance_and_reversed_native_orientation(self):
        chart=weighted()
        face=make_face(chart)
        for uv in ((.21,.34),(.64,.8),(.91,.18)):
            point,du,dv=native_d1(chart,uv)
            ray=(-du.cross(dv).normalized()+du.normalized()*.22+dv.normalized()*.11).normalized()
            origin=point-ray*6.7
            for side in (face,-face):
                with self.subTest(uv=uv,orientation=side.wrapped.Orientation()):
                    foot=forward_rational_bezier_point(origin,ray*3.,side)
                    self.assert_world(foot.point,point)
                    self.assertAlmostEqual(foot.distance,6.7,places=8)
                    self.assertAlmostEqual(foot.uv[0],uv[0],places=8)
                    self.assertAlmostEqual(foot.uv[1],uv[1],places=8)

    def test_trimmed_native_edge_and_corner_survive_but_outside_ray_never_clamps(self):
        chart=weighted(frame=cad.Plane.XY)
        trimmed=make_face(chart,(.18,.85,.21,.73))
        for uv,role in (((.18,.44),'u-min'),((.85,.73),'u-max/v-max'),((.58,.56),'rational-bezier-ray-interior')):
            point,_,_=native_d1(chart,uv)
            hit=forward_rational_bezier_point(point+cad.Vector(0,0,4),(0,0,-2),trimmed,subtrim=True)
            self.assert_world(hit.point,point)
            self.assertEqual(hit.role,role)
        point,_,_=native_d1(chart,(.92,.49))
        with self.assertRaisesRegex(ValueError,'no verified hit'):
            forward_rational_bezier_point(point+cad.Vector(0,0,4),(0,0,-1),trimmed,subtrim=True)
        self.assert_world(forward_rational_bezier_point(point+cad.Vector(0,0,4),(0,0,-1),make_face(chart)).point,point)

    def test_tangential_direction_and_wrong_chart_are_not_silently_redirected(self):
        flat=weighted(curved=False,frame=cad.Plane.XY)
        with self.assertRaisesRegex(ValueError,'single forward intersection'):
            forward_rational_bezier_point(cad.Vector(-2,4,0),(1,0,0),make_face(flat))
        with self.assertRaisesRegex(ValueError,'full positive-weight'):
            forward_rational_bezier_point(cad.Vector(4,2,2),(0,0,-1),make_face(curved_chart()))
