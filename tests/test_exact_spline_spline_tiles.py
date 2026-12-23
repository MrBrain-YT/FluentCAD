"""Reconcile different native B-spline knot grids without losing intersections."""
import unittest

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.GeomConvert import GeomConvert

from UI.model.exact_spline_spline_section import exact_spline_spline_sections
from test_exact_spline_spline_openings import intervals
from test_exact_spline_spline_recovered import pair,point
from test_spline_projection_openings import with_openings


def tiled(face, uk, vk, trim=(0.,1.,0.,1.)):
    native=GeomConvert.SurfaceToBSplineSurface_s(BRep_Tool.Surface_s(face.wrapped))
    for value in uk:
        native.InsertUKnot(value,1,1.e-10,True)
    for value in vk:
        native.InsertVKnot(value,1,1.e-10,True)
    return cad.Face(BRepBuilderAPI_MakeFace(native,*trim,1.e-7).Face())


class ExactSplineSplineTilesTest(unittest.TestCase):
    def assert_intervals(self, parts, expected):
        self.assertEqual(len(parts),len(expected))
        for actual,bounds in zip(intervals(parts),expected,strict=True):
            for x,y in zip(actual,bounds,strict=True):
                self.assertAlmostEqual(x,y,places=7)

    def test_independent_u_v_knot_grids_and_swapped_reversed_face_do_not_split_branch(self):
        first,second=pair(swap=True)
        a=tiled(first,(.29,.82),(.18,.48,.7))
        b=tiled(second,(.29,.62),(.38,.72))
        branch,=exact_spline_spline_sections(a,b)
        self.assert_intervals((branch,),((0.,1.),))
        self.assertEqual(branch.geom_type,cad.GeomType.BSPLINE)
        for t in (0.,.11,.18,.29,.48,.62,.7,.82,.95,1.):
            self.assertLess(branch.distance_to(cad.Vertex(*point(t))),2.e-7)

    def test_trimmed_tiled_and_polynomial_overlap_preserves_exact_opening_cut(self):
        first,second=pair()
        a=tiled(first,(.28,.8),(.2,.48,.57,.8),trim=(.1,.9,.13,.86))
        b=tiled(second,(.23,.51),(.24,.55,.71),trim=(.05,.91,.19,.91))
        a=with_openings(a,((.24,.39,.33,.41),))
        b=with_openings(b,((.25,.4,.64,.69),))
        parts=exact_spline_spline_sections(a,b)
        self.assert_intervals(parts,((.19,.33),(.41,.64),(.69,.86)))
        for v in (.23,.3,.44,.53,.58,.71,.83):
            self.assertLess(min(part.distance_to(cad.Vertex(*point(v))) for part in parts),2.e-7)
