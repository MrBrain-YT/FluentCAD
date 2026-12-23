"""Finite offset and resized UV charts are composed in their true shared domain."""
import unittest

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace

from UI.model.exact_spline_spline_section import exact_spline_spline_sections
from test_exact_spline_spline_openings import intervals
from test_exact_spline_spline_recovered import pair,point
from test_spline_projection_openings import with_openings


def trim(face, limits):
    return cad.Face(BRepBuilderAPI_MakeFace(BRep_Tool.Surface_s(face.wrapped),*limits,1.e-7).Face())


class ExactSplineSplinePartialOverlapTest(unittest.TestCase):
    def assert_intervals(self, parts, expected):
        self.assertEqual(len(parts),len(expected))
        for actual,bounds in zip(intervals(parts),expected,strict=True):
            for x,y in zip(actual,bounds,strict=True):
                self.assertAlmostEqual(x,y,places=7)

    def test_exact_common_rectangle_of_independently_bounded_oriented_faces(self):
        first,second=pair(swap=True)
        a=trim(first,(.03,.96,.08,.72))
        b=trim(second,(.29,.94,.10,.9))
        branches=exact_spline_spline_sections(a,b)
        self.assert_intervals(branches,((.29,.72),))
        for t in (.29,.4,.65,.72):
            self.assertLess(branches[0].distance_to(cad.Vertex(*point(t))),2.e-7)
        reverse=exact_spline_spline_sections(b,a)
        self.assert_intervals(reverse,((.29,.72),))
        self.assertLess((reverse[0].position_at(0.)-branches[0].position_at(1.)).length,2.e-7)

    def test_native_opening_outside_the_overlap_no_longer_falsely_consumes_branch(self):
        first,second=pair(swap=True)
        a=with_openings(trim(first,(.03,.96,.08,.88)),((.24,.39,.18,.22),(.26,.39,.42,.51)))
        b=with_openings(trim(second,(.3,.94,.10,.9)),((.62,.68,.61,.77),))
        self.assert_intervals(exact_spline_spline_sections(a,b),((.3,.42),(.51,.62),(.68,.88)))
