"""Finite line-trim clipping on native spline faces, not rectangular envelopes."""
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge,BRepBuilderAPI_MakeFace,BRepBuilderAPI_MakeWire
from OCP.BRepLib import BRepLib
from OCP.GCE2d import GCE2d_MakeSegment
from OCP.Geom import Geom_BezierSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.gp import gp_Pnt,gp_Pnt2d
from scipy.optimize import brentq

from UI.model.curve_spans import native_curve
from UI.model.exact_spline_spline_section import exact_spline_spline_sections
from test_distinct_weight_spline_intersection import expected,face
from test_exact_spline_spline_openings import intervals
from test_spline_projection_openings import with_openings


LOWER=((.62,.10),(1.,.10),(1.,.92),(0.,.92),(0.,.70))
UPPER_SWAPPED=((.22,0.),(.96,0.),(.96,.39),(.55,1.),(.22,1.))


def polygonal_face(source,vertices):
    surface=BRep_Tool.Surface_s(source.wrapped) if isinstance(source,cad.Face) else source
    wire=BRepBuilderAPI_MakeWire()
    for a,b in zip(vertices,(*vertices[1:],vertices[0]),strict=True):
        parametric=GCE2d_MakeSegment(gp_Pnt2d(*a),gp_Pnt2d(*b)).Value()
        wire.Add(BRepBuilderAPI_MakeEdge(parametric,surface).Edge())
    shape=BRepBuilderAPI_MakeFace(surface,wire.Wire(),True).Face()
    if not BRepLib.BuildCurves3d_s(shape,1.e-10):
        raise AssertionError('The fixture needs actual line pcurves and physical boundary edges.')
    built=cad.Face(shape)
    if not built.is_valid:
        raise AssertionError('The face must have a valid finite outer wire.')
    return built


def weighted_sections(first,second,axis='u',**kwargs):
    return exact_spline_spline_sections(first,second,transverse_axis=axis,weighted=True,
                                       distinct_weights=True,outer_chamfer=True,**kwargs)


def lower_crossing():
    return brentq(lambda v:expected(v)[0]/(8.*.62)+(v-.10)/.60-1.,.30,.46)


def upper_crossing():
    return brentq(lambda v:v+(.96-.55)/(1.-.39)*(1.-expected(v)[0]/8.-.39)-.96,.68,.86)


class ExactSplineOuterChamferTest(TestCase):
    def assert_section(self,first,second,parts,wanted):
        np.testing.assert_allclose(intervals(parts),wanted,atol=2.e-7,rtol=0.)
        for lo,hi in wanted:
            for v in (lo,(lo+hi)*.5,hi):
                p=cad.Vertex(*expected(v))
                self.assertLess(min(edge.distance_to(p) for edge in parts),2.e-7)
                self.assertLess(max(first.distance_to(p),second.distance_to(p)),2.e-7)
        for edge in parts:
            self.assertTrue(native_curve(edge)[0].IsRational())
            point=edge.position_at(.5)
            self.assertGreater(first.normal_at(point).cross(second.normal_at(point)).dot(
                edge.tangent_at(.5)),1.e-6)

    def test_exact_native_diagonal_removes_material_not_just_box_overlap(self):
        first,second=face(False,tiled=True),face(True,tiled=True,swapped=True)
        cut=polygonal_face(first,LOWER)
        lo=lower_crossing()
        for a,b,axis in ((cut,second,'u'),(second,cut,'v')):
            with self.subTest(reversed=a is second):
                parts=weighted_sections(a,b,axis)
                self.assert_section(a,b,parts,((lo,.92),))
                self.assertGreater(parts[0].distance_to(cad.Vertex(*expected(.27))),.4)
        with self.assertRaisesRegex(ValueError,'rectangular UV sides'):
            exact_spline_spline_sections(cut,second,weighted=True,distinct_weights=True)

    def test_two_independent_physical_chamfers_clip_opposite_ends(self):
        first=polygonal_face(face(False,tiled=True),LOWER)
        second=polygonal_face(face(True,tiled=True,swapped=True),UPPER_SWAPPED)
        lo,hi=lower_crossing(),upper_crossing()
        self.assertLess(lo,hi)
        for a,b,axis in ((first,second,'u'),(second,first,'v')):
            with self.subTest(reversed=a is second):
                self.assert_section(a,b,weighted_sections(a,b,axis),((lo,hi),))

    def test_real_opening_and_outer_trim_clip_different_finite_intervals(self):
        primary=polygonal_face(face(False,tiled=True),LOWER)
        first=with_openings(primary,((.24,.44,.55,.63),))
        second=face(True,tiled=True,swapped=True)
        parts=weighted_sections(first,second)
        self.assert_section(first,second,parts,((lower_crossing(),.55),(.63,.92)))
        self.assertGreater(min(edge.distance_to(cad.Vertex(*expected(.59))) for edge in parts),.15)

    def test_nonconvex_and_fake_chamfers_are_refused(self):
        first,second=face(False,tiled=True),face(True,tiled=True)
        concave=polygonal_face(first,((0.,.10),(1.,.10),(1.,.92),(.50,.55),(0.,.92)))
        with self.assertRaisesRegex(ValueError,'single-chamfer native outer wire'):
            weighted_sections(concave,second)
        with self.assertRaisesRegex(ValueError,'reviewed outer chamfer'):
            weighted_sections(first,second)
        with self.assertRaisesRegex(ValueError,'fixed interior spline axis'):
            weighted_sections(polygonal_face(first,LOWER),second,'mixed')

    def test_coincident_supporting_line_cannot_be_a_transverse_outer_owner(self):
        def patch(second):
            poles=TColgp_Array2OfPnt(1,2,1,2)
            for u in (0,1):
                for v in (0,1):
                    poles.SetValue(u+1,v+1,gp_Pnt(6.*u,6.*v,.15*u*v+(v+.4 if second else u)))
            return Geom_BezierSurface(poles)

        first=polygonal_face(patch(False),((0.,0.),(.4,0.),(1.,.6),(1.,1.),(0.,1.)))
        second=cad.Face(BRepBuilderAPI_MakeFace(patch(True),0.,1.,0.,1.,1.e-7).Face())
        with self.assertRaisesRegex(ValueError,'touches or follows the finite native outer chamfer'):
            exact_spline_spline_sections(first,second,outer_chamfer=True)
