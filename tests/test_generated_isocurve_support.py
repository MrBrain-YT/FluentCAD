"""Exact native extrusion/revolution parameter curves and adjustable inspection."""
import math
import unittest
from unittest.mock import patch

import build123d as cad
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy,BRepBuilderAPI_MakeFace
from OCP.BRepTools import BRepTools
from OCP.Geom import Geom_SurfaceOfLinearExtrusion,Geom_SurfaceOfRevolution
from OCP.gp import gp_Ax1,gp_Dir,gp_Pnt
from PySide6 import QtWidgets

from UI.main.isocurve_dialog import ISOCURVE_ACTORS
from UI.model.cad_curvature import edge_comb
from UI.model.curve_spans import native_curve
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.generated_isocurve_support import certify_generated_isocurve_support
from UI.model.legacy_conversion import encode_body
from UI.model.surface_isocurves import face_isocurves
from test_analytic_isocurve_trim import trimmed
from test_planar_patch_surface import _brep
import test_fusion_fillet_flow as flow_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget


def extruded_surface():
    edge=cad.Edge.make_bezier((0,0,0),(2,3,0),(5,0,0),weights=[1.,.8,1.])
    curve,_,_=native_curve(edge)
    return Geom_SurfaceOfLinearExtrusion(curve,gp_Dir(0,0,1))


def revolution_surface():
    edge=cad.Edge.make_bezier((3,0,0),(5,0,2),(4,0,6),weights=[1.,1.4,1.])
    curve,_,_=native_curve(edge)
    return Geom_SurfaceOfRevolution(curve,gp_Ax1(gp_Pnt(),gp_Dir(0,0,1)))


def extrusion_solid():
    edge=cad.Edge.make_bezier((0,0,0),(2,3,0),(5,0,0))
    a,b=edge.position_at(0.),edge.position_at(1.)
    wire=cad.Wire([edge,cad.Edge.make_line(b,(5,-3,0)),cad.Edge.make_line((5,-3,0),(0,-3,0)),
                   cad.Edge.make_line((0,-3,0),a)])
    return cad.Solid.extrude(cad.Face(wire),(0,0,4))


class GeneratedIsocurveModelTest(unittest.TestCase):
    def assert_uv_segment(self,face,edge,index,fixed,interval):
        adaptor=BRepAdaptor_Surface(face.wrapped,True)
        for t,point in zip(interval,(edge.start_point(),edge.end_point()),strict=True):
            uv=(fixed,t) if index==0 else (t,fixed)
            np.testing.assert_allclose(tuple(point),adaptor.Value(*uv).Coord(),atol=1.e-7,rtol=0.)
        self.assertTrue(edge.is_valid)
        for t in (.15,.45,.75,.9):
            vertex=cad.Vertex(*edge.position_at(t))
            self.assertLess(face.distance_to(vertex),3.e-6)

    def test_native_rational_extrusion_trimmed_by_hole_on_rotated_reversed_face(self):
        support=extruded_surface()
        original=trimmed(support,(0.,1.),(0.,4.),((.5,2.,.15),))
        self.assertTrue(original.is_valid)
        pose=cad.Location((6,-8,3),(20,-31,47))
        for face in (original, -original.moved(pose)):
            before=_brep(face)
            curves=face_isocurves(face,1,1)
            self.assertEqual(len(curves.constant_u),2)
            self.assertEqual(len(curves.constant_v),2)
            self.assertAlmostEqual(sum(e.length for e in curves.constant_u),3.7,delta=2.e-6)
            for edge,interval in zip(curves.constant_u,((0.,1.85),(2.15,4.)),strict=True):
                self.assertEqual(edge.geom_type,cad.GeomType.LINE)
                self.assert_uv_segment(face,edge,0,.5,interval)
                self.assertTrue(all(tooth.magnitude_per_mm==0. for tooth in edge_comb(edge,12)))
            for edge,interval in zip(curves.constant_v,((0.,.35),(.65,1.)),strict=True):
                self.assertEqual(edge.geom_type,cad.GeomType.BEZIER)
                self.assert_uv_segment(face,edge,1,2.,interval)
                self.assertGreater(max(t.magnitude_per_mm for t in edge_comb(edge,12)),.01)
            self.assertEqual(_brep(face),before)

    def test_full_period_revolution_meridians_and_wrapped_hole_retain_native_curvature(self):
        support=revolution_surface()
        original=trimmed(support,(0.,math.tau),(0.,1.),((math.pi,.5,.15),))
        pose=cad.Location((-2,4,7),(15,23,-12))
        face=-original.moved(pose)
        before=_brep(face)
        curves=face_isocurves(face,1,1)
        self.assertEqual(len(curves.constant_u),2)
        self.assertEqual(len(curves.constant_v),1)
        for edge,interval in zip(curves.constant_u,((0.,.35),(.65,1.)),strict=True):
            self.assertEqual(edge.geom_type,cad.GeomType.BEZIER)
            self.assert_uv_segment(face,edge,0,math.pi,interval)
        circle,=curves.constant_v
        self.assertEqual(circle.geom_type,cad.GeomType.CIRCLE)
        self.assertFalse(circle.is_closed)
        self.assertAlmostEqual(circle.length,circle.radius*(math.tau-.3),delta=1.e-6)
        self.assert_uv_segment(face,circle,1,.5,(math.pi+.15,math.pi-.15+math.tau))
        for tooth in edge_comb(circle,16):
            self.assertAlmostEqual(tooth.magnitude_per_mm,1./circle.radius,places=7)
        self.assertEqual(_brep(face),before)
        full=trimmed(support,(0.,math.tau),(0.,1.),())
        complete=face_isocurves(full,3,3)
        self.assertTrue(all(edge.is_closed for edge in complete.constant_v))

    def test_uncertified_transverse_tangent_and_meridian_axis_are_rejected(self):
        edge=cad.Edge.make_bezier((0,0,0),(0,0,2),(4,0,4))
        curve,_,_=native_curve(edge)
        support=Geom_SurfaceOfLinearExtrusion(curve,gp_Dir(0,0,1))
        face=cad.Face(BRepBuilderAPI_MakeFace(support,0.,1.,0.,2.,1.e-7).Face())
        with self.assertRaisesRegex(ValueError,'transverse tangent|valid bounded'):
            certify_generated_isocurve_support(face,((0.,1.),(0.,2.)))
        edge=cad.Edge.make_bezier((0,0,0),(2,0,2),(3,0,5))
        curve,_,_=native_curve(edge)
        support=Geom_SurfaceOfRevolution(curve,gp_Ax1(gp_Pnt(),gp_Dir(0,0,1)))
        face=cad.Face(BRepBuilderAPI_MakeFace(support,0.,math.pi,0.,1.,1.e-7).Face())
        with self.assertRaisesRegex(ValueError,'touches|valid bounded'):
            certify_generated_isocurve_support(face,((0.,math.pi),(0.,1.)))


class GeneratedIsocurveViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_solid_inspection_controls_reuse_native_geometry_and_clear_read_only(self):
        fixture=flow_fixture.FusionModifyFlowTest()
        fixture.setUpClass()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        owner,manager=fixture.owner,fixture.owner.action_manager
        shape=extrusion_solid()
        step=Feature.create('Native extruded spline','frozen_body',{'brep':encode_body(cad.Part([shape]))})
        graph=FeatureGraph([step])
        manager.install_parametric_graph(graph,reset_history=True)
        index=next(i for i,f in enumerate(manager.current_part.faces()) if f.geom_type==cad.GeomType.EXTRUSION)
        manager.selected_face_id=index
        manager.selected_face_ids={index}
        self.assertTrue(owner.inspect_solid_analysis('isocurve'))
        dialog=owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget,dialog)
        self.assertIsNotNone(dialog.rendered,dialog.message.text())
        cache=dialog.rendered
        self.assertTrue(dialog.comb.isEnabled())
        self.assertFalse(dialog.form.isRowVisible(dialog.comb_density))
        native=manager.current_part
        # The renderer may cache or discard triangulations when an overlay
        # closes. Compare the underlying BREP on a detached, mesh-free copy.
        def native_brep(shape):
            copied=BRepBuilderAPI_Copy(shape.wrapped,True,False)
            detached=copied.Shape()
            BRepTools.Clean_s(detached)
            return _brep(cad.Part(cad.Compound(detached).solids()))
        original=native_brep(native)
        dialog.comb.setChecked(True)
        self.assertTrue(dialog.form.isRowVisible(dialog.comb_density))
        actor=manager.plotter.actors[ISOCURVE_ACTORS[2]]
        self.assertFalse(actor.GetPickable())
        first_count=actor.GetMapper().GetInput().GetNumberOfLines()
        dialog.comb_family.setCurrentIndex(dialog.comb_family.findData('u'))
        self.assertNotIn(ISOCURVE_ACTORS[2],manager.plotter.actors)
        self.assertIn('no defined curved samples',dialog.message.text())
        dialog.comb_family.setCurrentIndex(dialog.comb_family.findData('v'))
        self.assertIn(ISOCURVE_ACTORS[2],manager.plotter.actors)
        dialog.comb_density.setValue(64)
        actor=manager.plotter.actors[ISOCURVE_ACTORS[2]]
        self.assertGreater(actor.GetMapper().GetInput().GetNumberOfLines(),first_count)
        with patch('UI.main.isocurve_dialog.edge_comb',side_effect=AssertionError('scale must reuse samples')):
            dialog.comb_scale.setValue(160)
        self.assertIs(dialog.rendered,cache)
        self.assertIn('Sampled local isocurve curvature',dialog.message.text())
        dialog.reject()
        self.assertIs(manager.parametric_graph,graph)
        self.assertIs(manager.current_part,native)
        self.assertEqual(native_brep(manager.current_part),original)
        self.assertFalse(manager.graph_undo)
        self.assertFalse(any(name in manager.plotter.actors for name in ISOCURVE_ACTORS))
