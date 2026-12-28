"""Finite line/arc trim witnesses for exact intersections of native spline faces."""
import math
from unittest import TestCase

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge,BRepBuilderAPI_MakeFace,BRepBuilderAPI_MakeWire
from OCP.BRepLib import BRepLib
from OCP.GCE2d import GCE2d_MakeSegment
from OCP.Geom2d import Geom2d_Circle,Geom2d_Ellipse
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2d,gp_Dir2d,gp_Pnt2d
from scipy.optimize import brentq

from UI.model.exact_spline_spline_section import exact_spline_spline_sections
from test_distinct_weight_spline_intersection import expected,face
from test_exact_spline_spline_openings import intervals
from test_spline_projection_openings import with_native_conic_hole


def arc_hole(support,center,radii,limits,*,angle=0.,chord=False):
    axis=gp_Ax2d(gp_Pnt2d(*center),gp_Dir2d(math.cos(angle),math.sin(angle)))
    conic=(Geom2d_Circle(axis,radii[0],True) if radii[0]==radii[1]
           else Geom2d_Ellipse(axis,*radii,True))
    native=BRep_Tool.Surface_s(support.wrapped)
    wire=BRepBuilderAPI_MakeWire()
    for lo,hi in zip(limits,limits[1:]):
        wire.Add(BRepBuilderAPI_MakeEdge(conic,native,lo,hi).Edge())
    if chord:
        line=GCE2d_MakeSegment(conic.Value(limits[-1]),conic.Value(limits[0])).Value()
        wire.Add(BRepBuilderAPI_MakeEdge(line,native).Edge())
    maker=BRepBuilderAPI_MakeFace(support.wrapped)
    maker.Add(TopoDS.Wire_s(wire.Wire().Reversed()))
    result=maker.Face()
    if not BRepLib.BuildCurves3d_s(result,1.e-10):
        raise AssertionError('The fixture needs actual bounded native pcurves.')
    built=cad.Face(result)
    if not built.is_valid:
        raise AssertionError('The native line/conic opening must be valid.')
    return built


def sections(first,second,axis='u'):
    return exact_spline_spline_sections(first,second,transverse_axis=axis,weighted=True,distinct_weights=True)


class SplinePairBoundedConicOpeningTest(TestCase):
    def assert_intervals(self, parts,want,first,second):
        np.testing.assert_allclose(intervals(parts),want,atol=2.e-7,rtol=0.)
        for lo,hi in want:
            for v in (lo,(lo+hi)*.5,hi):
                p=cad.Vertex(*expected(v))
                self.assertLess(min(edge.distance_to(p) for edge in parts),2.e-7)
                self.assertLess(max(first.distance_to(p),second.distance_to(p)),2.e-7)
        for edge in parts:
            self.assertTrue(edge.is_valid)
            self.assertFalse(edge.is_closed)
            point=edge.position_at(.5)
            self.assertGreater(first.normal_at(point).cross(second.normal_at(point)).dot(
                edge.tangent_at(.5)),1.e-6)

    def test_multi_arc_native_ellipse_matches_single_closed_pcurve_under_reversal(self):
        first,second=face(False,tiled=True),face(True,tiled=True,swapped=True)
        center,radii,angle=(.328,.48),(.087,.071),.34
        one=with_native_conic_hole(first,center=center,radii=radii,rotation=angle)
        split=arc_hole(first,center,radii,(.13,1.18,2.4,4.35,.13+math.tau),angle=angle)
        self.assertEqual(len(tuple(split.inner_wires())[0].edges()),4)
        reference=intervals(sections(one,second))
        self.assertEqual(len(reference),2)
        for a,b,axis in ((split,second,'u'),(second,split,'v')):
            with self.subTest(reversed=a is second):
                actual=sections(a,b,axis)
                self.assert_intervals(actual,reference,a,b)
                self.assertGreater(min(edge.distance_to(cad.Vertex(*expected(.48))) for edge in actual),.2)

    def test_chord_and_native_arc_produce_distinct_real_crossings(self):
        first,second=face(False,tiled=True),face(True,tiled=True,swapped=True)
        center=(.335,.48)
        radius=.10
        cut=arc_hole(first,center,(radius,radius),(math.pi*.5,math.pi*1.5),chord=True)

        def xy(v):
            return expected(v)[0]/8.,v

        def circle(v):
            return math.dist(xy(v),center)-radius

        def chord(v):
            return xy(v)[0]-center[0]

        lo=brentq(circle,.37,.40)
        hi=brentq(circle,.56,.59)
        begin=brentq(chord,.42,.48)
        end=brentq(chord,.50,.58)
        self.assertLess(lo,begin)
        self.assertLess(end,hi)
        for a,b,axis in ((cut,second,'u'),(second,cut,'v')):
            with self.subTest(reversed=a is second):
                result=sections(a,b,axis)
                self.assert_intervals(result,((.22,lo),(begin,end),(hi,.92)),a,b)
                for v in ((lo+begin)*.5,(end+hi)*.5):
                    self.assertGreater(min(edge.distance_to(cad.Vertex(*expected(v))) for edge in result),.02)

    def test_conic_extension_outside_finite_arc_cannot_cut_material(self):
        first,second=face(False,tiled=True),face(True,tiled=True,swapped=True)
        center,radius=(.332,.48),.10
        cut=arc_hole(first,center,(radius,radius),(math.pi*.5,math.pi*1.5),chord=True)
        # Both full-circle roots lie to the right of the chord. The left
        # half-circle is the only arc physically present in the BREP.
        for limits in ((.37,.40),(.56,.59)):
            root=brentq(lambda v:math.dist((expected(v)[0]/8.,v),center)-radius,*limits)
            self.assertGreater(expected(root)[0]/8.,center[0])
        self.assert_intervals(sections(cut,second),((.22,.92),),cut,second)

    def test_exact_arc_chord_junction_remains_ambiguous(self):
        first,second=face(False,tiled=True),face(True,tiled=True,swapped=True)
        center=(expected(.38)[0]/8.,.48)
        cut=arc_hole(first,center,(.10,.10),(math.pi*.5,math.pi*1.5),chord=True)
        with self.assertRaisesRegex(ValueError,'touches or follows a native opening boundary'):
            sections(cut,second)
