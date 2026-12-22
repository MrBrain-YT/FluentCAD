"""One exact periodic seam and complete native meridian for Split Body."""
import math
import unittest

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeEdge,BRepBuilderAPI_MakeFace
from OCP.gp import gp_Pnt,gp_Vec
from scipy.integrate import quad
from scipy.optimize import brentq

from UI.model.generated_split_tool import extend_generated_split_tool,GENERATED_SPLIT_TOOL
from UI.model.split_body_surface import split_body_with_surface
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.body_visibility import solid_body_reference
from UI.model.legacy_conversion import encode_body
from test_generated_isocurve_support import revolution_surface
from test_planar_patch_surface import _brep


def cutter():
    return cad.Face(BRepBuilderAPI_MakeFace(revolution_surface(),.4,2.,.15,.85,1.e-7).Face())


def stock():
    return cad.Solid.make_box(12.,12.,4.,cad.Plane((-6.,-6.,1.)))


def swept_volume():
    basis=revolution_surface().BasisCurve()
    low,high=[brentq(lambda t:basis.Value(t).Z()-z,0.,1.) for z in (1.,5.)]
    p,v=gp_Pnt(),gp_Vec()
    def f(t):
        basis.D1(t,p,v)
        return math.pi*p.X()**2*v.Z()
    return quad(f,low,high,epsabs=1.e-10)[0]


class GeneratedRevolutionSplitTest(unittest.TestCase):
    def test_exact_full_native_period_closes_seam_and_preserves_meridian(self):
        face=cutter()
        body=stock()
        source_before=_brep(face)
        complete=extend_generated_split_tool(face,body)
        self.assertEqual(complete.geom_type,cad.GeomType.REVOLUTION)
        b=BRepAdaptor_Surface(complete.wrapped,True)
        a=BRepAdaptor_Surface(face.wrapped,True)
        self.assertAlmostEqual(b.LastUParameter()-b.FirstUParameter(),math.tau,places=7)
        self.assertAlmostEqual(b.FirstVParameter(),0.,places=7)
        self.assertAlmostEqual(b.LastVParameter(),1.,places=7)
        for u in (.4,1.3,2.):
            for v in (.15,.45,.85):
                self.assertLess(a.Value(u,v).Distance(b.Value(u,v)),1.e-8)
        self.assertEqual(len([e for e in complete.edges() if BRep_Tool.IsClosed_s(e.wrapped,complete.wrapped)]),1)
        self.assertEqual(len([e for e in complete.edges() if e.is_closed and e.geom_type==cad.GeomType.CIRCLE]),2)
        self.assertEqual(_brep(face),source_before)

    def test_stock_partition_matches_independent_native_meridian_volume_integral(self):
        face=cutter()
        body=stock()
        part=cad.Part([body])
        with self.assertRaisesRegex(ValueError,'does not divide'):
            split_body_with_surface(part,0,face)
        before=_brep(body)
        for pose in (cad.Location(),cad.Location((6,-8,3),(20,-31,47))):
            a=body.moved(pose)
            b=-face.moved(pose)
            result=split_body_with_surface(cad.Part([a]),0,b,extend=True,generated_tool=True)
            self.assertEqual(len(result.solids()),2)
            observed=sorted(piece.volume for piece in result.solids())
            expected=sorted((swept_volume(),body.volume-swept_volume()))
            for actual,wanted in zip(observed,expected,strict=True):
                self.assertAlmostEqual(actual,wanted,delta=max(2.e-6,3.e-7*wanted))
        self.assertEqual(_brep(body),before)

    def test_partial_revolution_solid_face_persistent_reference_can_split_other_body(self):
        surface=revolution_surface()
        curve=surface.BasisCurve()
        edge=cad.Edge(BRepBuilderAPI_MakeEdge(curve,curve.FirstParameter(),curve.LastParameter()).Edge())
        a,b=edge.position_at(0.),edge.position_at(1.)
        wire=cad.Wire([edge,cad.Edge.make_line(b,(0.,0.,b.Z)),
                      cad.Edge.make_line((0.,0.,b.Z),(0.,0.,a.Z)),
                      cad.Edge.make_line((0.,0.,a.Z),a)])
        tool=cad.revolve(cad.Face(wire),cad.Axis.Z,150.).solids()[0]
        base=Feature.create('Stock and partial revolution','frozen_body',{'brep':encode_body(cad.Part([stock(),tool]))})
        graph=FeatureGraph([base])
        names=graph.body_names[base.id]
        idx=next(i for i,f in enumerate(graph.latest_solid.faces()) if f.geom_type==cad.GeomType.REVOLUTION)
        ref=make_reference(base.id,graph.latest_solid,'face',idx,names,body_frame=True)
        args={'target':solid_body_reference(graph.latest_solid.solids(),names,0),
              'surface_tool':{'kind':'face','reference':ref},'extend_tool':True,GENERATED_SPLIT_TOOL:True}
        feature=Feature.create('Full native surface split','split_body',args,base.id)
        built=graph.inserting(len(graph.features),[feature])
        self.assertEqual(len(built.latest_solid.solids()),3)
        self.assertTrue(built.latest_solid.solids()[-1].is_same(graph.latest_solid.solids()[-1]))
        self.assertAlmostEqual(built.latest_solid.volume,graph.latest_solid.volume,delta=5.e-8*graph.latest_solid.volume)

    def test_tool_cannot_be_extended_in_meridian_beyond_original_finite_generator(self):
        face=cutter()
        overlong=cad.Solid.make_box(12.,12.,10.,cad.Plane((-6.,-6.,-2.)))
        with self.assertRaisesRegex(ValueError,'does not divide'):
            split_body_with_surface(cad.Part([overlong]),0,face,extend=True,generated_tool=True)
