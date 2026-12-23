"""Certified polygonal spline offsets retain native inner trim curves."""

import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepTools import BRepTools
from OCP.Geom2d import Geom2d_Circle
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2d,gp_Dir2d,gp_Pnt2d

from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.polygonal_spline_offset import (
    POLYGON_SPLINE_OFFSET_KIND,PRESERVE_POLYGON_OFFSET_ARCHIVE,PRESERVE_POLYGON_OFFSET_HOLES,
    _from_pcurve,polygonal_spline_offset,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND
from test_polygonal_spline_offset import polynomial_face,PolygonalSplineOffsetTest
from test_round_face_modifications import _brep,_frozen
from test_sheet_base_flange import archive_version


def offset_holes(*,bspline=False):
    face=polynomial_face(bspline=bspline)
    support=BRep_Tool.Surface_s(face.wrapped)
    builder=BRepBuilderAPI_MakeFace(face.wrapped)
    # Keep a native UV circle as well as a separate four-edge UV rectangle.
    circle=Geom2d_Circle(gp_Ax2d(gp_Pnt2d(.33,.36),gp_Dir2d(1.,0.)),.05)
    circular=cad.Wire([_from_pcurve(support,circle,0.,2.*math.pi)])
    rectangular=cad.Face(BRepBuilderAPI_MakeFace(support,.53,.61,.51,.60,1.e-7).Face()).outer_wire()
    for hole in (circular,rectangular):
        builder.Add(TopoDS.Wire_s(hole.wrapped.Reversed()))
    return cad.Face(builder.Face())


def model():
    solid=_frozen(cad.Solid.extrude(offset_holes(),(0.,0.,-3.)))
    base=FeatureGraph([solid])
    index=max((i for i,face in enumerate(base.latest_solid.faces()) if face.geom_type==cad.GeomType.BEZIER),
              key=lambda i:base.latest_solid.faces()[i].center().Z)
    extracted=Feature.create('Holed native polygon',EXTRACT_SOLID_FACE_KIND,
                             {'face':solid_face_extraction_reference(base,index)},solid.id)
    return base.inserting(len(base.features),[extracted]),extracted


class PolygonalSplineOffsetHolesTest(unittest.TestCase):
    def assert_trim(self,source,target):
        self.assertTrue(target.is_valid)
        self.assertEqual(target.wrapped.Orientation(),source.wrapped.Orientation())
        self.assertEqual(sorted(len(wire.edges()) for wire in target.inner_wires()),[1,4])
        for wire in source.inner_wires():
            prior=BRepTools.UVBounds_s(source.wrapped,wire.wrapped)
            candidates=[new for new in target.inner_wires() if len(new.edges())==len(wire.edges())]
            self.assertEqual(len(candidates),1)
            for before,after in zip(prior,BRepTools.UVBounds_s(target.wrapped,candidates[0].wrapped),strict=True):
                self.assertAlmostEqual(before,after,places=7)

    def test_exact_uv_circle_and_rectangle_keep_their_chart_on_signed_and_zero_offsets(self):
        for spline in (False,True):
            source=offset_holes(bspline=spline)
            if spline:
                source=-source.moved(cad.Location((8.,12.,-7.),(30.,-20.,17.)))
            self.assertTrue(source.is_valid)
            before=_brep(source)
            for offset in (.12,-.1,0.):
                with self.subTest(spline=spline,offset=offset):
                    target=polygonal_spline_offset(source,offset,preserve_holes=True)
                    self.assert_trim(source,target)
                    PolygonalSplineOffsetTest.assert_normal_displacement(
                        self,source,target,offset,((.2,.3),(.33,.36),(.58,.55),(.68,.4)))
            self.assertEqual(_brep(source),before)

    def test_explicit_hole_mode_is_required_and_does_not_apply_to_unholed_faces(self):
        with self.assertRaisesRegex(ValueError,'without holes'):
            polygonal_spline_offset(offset_holes(),.1)
        with self.assertRaisesRegex(ValueError,'one to sixteen'):
            polygonal_spline_offset(polynomial_face(),.1,preserve_holes=True)

    def test_existing_live_offset_command_records_hole_mode_and_roundtrips(self):
        import pyvista as pv
        from PySide6 import QtWidgets
        from UI.main.content import LayoutManager
        from UI.main.offset_surface_dialog import PolygonalSplineOffsetDialog
        from UI.model.ActionManager import ActionManager
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        graph,source=model()
        manager.install_parametric_graph(graph,reset_history=True)

        def review(dialog):
            self.assertIsInstance(dialog,PolygonalSplineOffsetDialog)
            dialog.distance.setText('.08')
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            dialog.accept()
            return dialog.result()

        owner.exec_viewport_tool=review
        self.assertTrue(owner.open_offset_surface(surface_id=source.id),owner.report_status.call_args_list)
        built=manager.parametric_graph
        result=built.features[-1]
        self.assertEqual(result.kind,POLYGON_SPLINE_OFFSET_KIND)
        self.assertTrue(result.parameters[PRESERVE_POLYGON_OFFSET_HOLES])
        self.assertIs(built.latest_solid,graph.latest_solid)
        self.assert_trim(built.results[source.id].face,built.results[result.id].face)
        with tempfile.TemporaryDirectory() as directory:
            loc=Path(directory)/'offset-preserved-inner-trims.fcad'
            save_snapshot(loc,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(loc),PRESERVE_POLYGON_OFFSET_ARCHIVE)
            *_,restored=load_snapshot(loc,include_feature_graph=True)
            self.assertEqual(restored.to_data(),built.to_data())
            self.assert_trim(restored.results[source.id].face,restored.results[result.id].face)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(result.id,manager.parametric_graph.results)
