"""Finite exact native spline outer restoration leaves all original holes."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepTools import BRepTools
from OCP.TopoDS import TopoDS
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.restore_spline_domain import RESTORE_NATIVE_SPLINE_DOMAIN,RESTORE_NATIVE_SPLINE_ARCHIVE,can_restore_spline_domain,restore_spline_domain
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.surface_body import SurfaceBody,RESTORE_OUTER_TRIM_KIND,EXTRACT_SOLID_FACE_KIND
from test_round_face_modifications import _frozen,_brep
from test_spline_range_split_body import patch
from test_sheet_base_flange import archive_version


def holed(bspline=False):
    face=patch(bspline)
    geometry=BRep_Tool.Surface_s(face.wrapped)
    builder=BRepBuilderAPI_MakeFace(face.wrapped)
    for u,v in ((.36,.41),(.56,.51)):
        hole=cad.Face(BRepBuilderAPI_MakeFace(geometry,u,u+.07,v,v+.08,1.e-7).Face()).outer_wire()
        builder.Add(TopoDS.Wire_s(hole.wrapped.Reversed()))
    return cad.Face(builder.Face())


def fixture():
    body=cad.Solid.extrude(holed(),(0.,0.,-3.))
    base=_frozen(body)
    graph=FeatureGraph([base])
    faces=graph.latest_solid.faces()
    index=max((i for i,f in enumerate(faces) if f.geom_type==cad.GeomType.BEZIER),key=lambda i:faces[i].center().Z)
    surface=Feature.create('Extracted trimmed surface',EXTRACT_SOLID_FACE_KIND,
                           {'face':solid_face_extraction_reference(graph,index)},base.id)
    graph=graph.inserting(len(graph.features),[surface])
    step=Feature.create('Restore finite spline domain',RESTORE_OUTER_TRIM_KIND,
                        {RESTORE_NATIVE_SPLINE_DOMAIN:True},surface.id)
    return graph,base,surface,step


class RestoreSplineDomainTest(unittest.TestCase):
    def test_exact_native_expansion_keeps_holes_position_orientation_and_source(self):
        for bspline in (False,True):
            source=holed(bspline)
            position=cad.Location((14.,5.,8.),(20.,-30.,10.))
            for face in (source,-source.moved(position)):
                with self.subTest(bspline=bspline,placed=face is not source):
                    old=_brep(face)
                    self.assertTrue(can_restore_spline_domain(SurfaceBody(face)))
                    result=restore_spline_domain(SurfaceBody(face)).face
                    self.assertEqual(BRepTools.UVBounds_s(result.wrapped),(0.,1.,0.,1.))
                    self.assertGreater(result.area,face.area+25.)
                    self.assertEqual(result.geom_type,face.geom_type)
                    self.assertEqual(len(result.inner_wires()),2)
                    for wire in face.inner_wires():
                        choices=[other for other in result.inner_wires()
                                 if (wire.center()-other.center()).length<1.e-8 and abs(wire.length-other.length)<1.e-8]
                        self.assertEqual(len(choices),1)
                    self.assertEqual(result.wrapped.Orientation(),face.wrapped.Orientation())
                    self.assertEqual(_brep(face),old)
                    self.assertFalse(can_restore_spline_domain(SurfaceBody(result)))

    def test_named_extracted_face_archive_keeps_original_body_surface_and_holes(self):
        graph,base,surface,step=fixture()
        original=graph.results[surface.id]
        built=graph.inserting(len(graph.features),[step])
        self.assertTrue(graph.latest_solid.solids()[0].is_same(built.latest_solid.solids()[0]))
        self.assertIs(built.results[surface.id],original)
        self.assertEqual(len(built.results[step.id].face.inner_wires()),2)
        with TemporaryDirectory() as loc:
            file=Path(loc,'restore.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),RESTORE_NATIVE_SPLINE_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertEqual(len(loaded.results[step.id].face.inner_wires()),2)
        self.assertIn(step.id,built.with_suppression([surface.id],True).blocked)

    def test_actual_restore_command_preview_cancel_and_commit(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,base,surface,step=fixture()
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)
        window=QtWidgets.QWidget()
        self.addCleanup(window.deleteLater)
        owner=SimpleNamespace(window=window,plotter=plotter,action_manager=manager,
                              _direct_model_allowed=lambda:True,_model_edit_baseline=lambda *args:lambda:True,
                              report_status=Mock())
        def reviewed(accepted):
            def run(dialog):
                self.assertEqual(dialog.windowTitle(),'Restore Outer Trim as Copy')
                self.assertIn('restore-outer-trim-preview',plotter.actors)
                self.assertIs(manager.parametric_graph,graph)
                return QtWidgets.QDialog.Accepted if accepted else QtWidgets.QDialog.Rejected
            owner.exec_viewport_tool=run
            return LayoutManager.open_restore_outer_trim(owner,surface.id)
        self.assertFalse(reviewed(False))
        self.assertIs(manager.parametric_graph,graph)
        self.assertTrue(reviewed(True))
        self.assertEqual(manager.parametric_graph.features[-1].parameters,step.parameters)
        self.assertTrue(manager.undo_solid())
