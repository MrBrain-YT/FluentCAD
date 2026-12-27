"""Distinct native openings remain holes, including their corners and narrow material webs."""
from unittest import TestCase

import build123d as cad

from UI.model.sketch_rational_bspline_point_projection import (
    closest_double_opened_rational_bspline_point, closest_multi_opened_rational_bspline_point,
    multi_opened_rational_bspline_point_domain,
)
from test_sketch_rational_bspline_point_projection import chart, face, normal_query
from test_spline_projection_openings import with_openings


HOLES=((2.4,3.05,-1.3,-.2),(2.4,3.05,.8,1.95),
       (3.55,4.4,-1.3,-.2),(4.55,5.35,.55,2.25))


def design(count=4):
    surface=chart()
    opened=with_openings(face(surface),tuple(reversed(HOLES[:count])))
    return surface,opened


class MultiOpenedRationalBSplinePointTest(TestCase):
    def test_each_opening_has_an_independent_nearest_native_wall(self):
        surface,opened=design()
        for uv,station,role in (((3.03,-.7),3.05,'opening-u-max'),((2.42,1.36),2.4,'opening-u-min'),
                                ((3.58,-.9),3.55,'opening-u-min'),((5.33,1.1),5.35,'opening-u-max')):
            with self.subTest(uv=uv):
                _,source=normal_query(surface,uv,.21)
                foot=closest_multi_opened_rational_bspline_point(source,opened)
                self.assertEqual(foot.uv[0],station)
                self.assertEqual(foot.role,role)
                self.assertAlmostEqual((foot.point-source).length,opened.distance_to(cad.Vertex(*source)),places=8)

    def test_three_openings_preserve_the_native_seam_and_thin_material_between_holes(self):
        surface,opened=design(3)
        _,_,actual=multi_opened_rational_bspline_point_domain(opened)
        self.assertEqual(actual,HOLES[:3])
        for uv,role in (((3.3,-.7),'u-knot'),((2.67,.29),'rational-bspline-interior'),
                        ((3.05,.8),'opening-u-max/opening-v-min')):
            with self.subTest(uv=uv):
                expected,source=normal_query(surface,uv,.27)
                point=closest_multi_opened_rational_bspline_point(source,-opened)
                self.assertLess((point.point-expected).length,2.e-8)
                self.assertEqual(point.role,role)
        with self.assertRaisesRegex(ValueError,'two disjoint'):
            closest_double_opened_rational_bspline_point(expected,opened)

    def test_unsupported_opening_counts_fail_closed(self):
        surface,_=design()
        fifth=(5.52,5.77,-.66,.2)
        for holes in ((),HOLES[:2],(*HOLES,fifth)):
            with self.subTest(count=len(holes)),self.assertRaisesRegex(ValueError,'three or four'):
                multi_opened_rational_bspline_point_domain(with_openings(face(surface),holes))
