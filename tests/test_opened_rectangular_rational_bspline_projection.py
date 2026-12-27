"""The outer trim and native opening walls are separate exact boundaries."""
from unittest import TestCase

import build123d as cad

from UI.model.sketch_rational_bspline_point_projection import (
    closest_double_opened_rational_bspline_point, closest_opened_rectangular_rational_bspline_point,
    closest_rectangular_rational_bspline_point, opened_rectangular_rational_bspline_point_domain,
)
from test_sketch_rational_bspline_point_projection import chart,face,normal_query
from test_spline_projection_openings import with_openings


BOUNDS=(2.25,5.6,-1.5,2.6)
HOLES=((2.55,3.08,-.8,.35),(3.65,4.45,.7,1.8))


def design(count=2):
    surface=chart()
    return surface,with_openings(face(surface,BOUNDS),HOLES[:count])


class OpenedRectangularRationalBSplineProjectionTest(TestCase):
    def test_both_inner_walls_and_outer_trim_boundaries_have_native_feet(self):
        surface,opened=design()
        for uv,axis,station,role in (((2.19,.66),0,2.25,'u-min'),
                                     ((4.94,2.75),1,2.6,'v-max'),
                                     ((3.06,-.12),0,3.08,'opening-u-max'),
                                     ((3.67,1.24),0,3.65,'opening-u-min')):
            with self.subTest(uv=uv):
                _,source=normal_query(surface,uv,.3)
                result=closest_opened_rectangular_rational_bspline_point(source,opened)
                self.assertEqual(result.uv[axis],station)
                self.assertEqual(result.role,role)
                self.assertAlmostEqual((result.point-source).length,opened.distance_to(cad.Vertex(*source)),places=8)

    def test_section_between_trim_and_single_opening_remains_material(self):
        surface,opened=design(1)
        _,bounds,holes=opened_rectangular_rational_bspline_point_domain(opened)
        self.assertEqual(bounds,BOUNDS)
        self.assertEqual(holes,HOLES[:1])
        point,source=normal_query(surface,(2.39,-.2),.23)
        found=closest_opened_rectangular_rational_bspline_point(source,-opened)
        self.assertEqual(found.role,'trimmed-rational-bspline-interior')
        self.assertLess((found.point-point).length,2.e-8)

    def test_full_faces_and_other_trim_solvers_do_not_relabel_this_case(self):
        surface,opened=design()
        full=with_openings(face(surface),HOLES)
        with self.assertRaisesRegex(ValueError,'rectangular weighted B-spline subtrim'):
            opened_rectangular_rational_bspline_point_domain(full)
        _,query=normal_query(surface,(3.06,-.12),.28)
        with self.assertRaisesRegex(ValueError,'complete weighted B-spline face'):
            closest_double_opened_rational_bspline_point(query,opened)
        with self.assertRaisesRegex(ValueError,'native parameters'):
            closest_rectangular_rational_bspline_point(query,opened)
