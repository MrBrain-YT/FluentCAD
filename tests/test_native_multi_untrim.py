"""One reviewed transaction restores several exact internal spline trim loops."""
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
from PySide6 import QtCore,QtWidgets
import pyvista as pv

from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.native_untrim import NATIVE_MULTI_UNTRIM,NATIVE_MULTI_UNTRIM_ARCHIVE,native_untrim_choices,untrim_native_loops
from UI.model.snapshot import save_snapshot,load_snapshot
from UI.model.split_face_review import native_face_area
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND,UNTRIM_KIND,SurfaceBody
from test_round_face_modifications import _frozen,_brep
from test_sheet_base_flange import archive_version
from test_spline_range_split_body import patch


def three_holes():
    face=patch()
    surface=BRep_Tool.Surface_s(face.wrapped)
    builder=BRepBuilderAPI_MakeFace(face.wrapped)
    for u,v in ((.35,.38),(.49,.54),(.58,.39)):
        hole=cad.Face(BRepBuilderAPI_MakeFace(surface,u,u+.055,v,v+.07,1.e-7).Face()).outer_wire()
        builder.Add(TopoDS.Wire_s(hole.wrapped.Reversed()))
    return cad.Face(builder.Face())


def fixture():
    body=cad.Solid.extrude(three_holes(),(0.,0.,-3.))
    base=_frozen(body)
    graph=FeatureGraph([base])
    faces=graph.latest_solid.faces()
    index=max((i for i,f in enumerate(faces) if f.geom_type==cad.GeomType.BEZIER),key=lambda i:faces[i].center().Z)
    surface=Feature.create('Three inner boundaries',EXTRACT_SOLID_FACE_KIND,
                           {'face':solid_face_extraction_reference(graph,index)},base.id)
    return graph.inserting(len(graph.features),[surface]),surface


class MultiNativeUntrimTest(unittest.TestCase):
    def test_exact_native_holes_restored_together_and_one_unreviewed_wire_preserved(self):
        face=-three_holes().moved(cad.Location((20.,5.,4.),(31.,-13.,50.)))
        old=_brep(face)
        body=SurfaceBody(face)
        choices=native_untrim_choices(body)
        self.assertEqual(len(choices),3)
        result,regions=untrim_native_loops(body,[choices[2][0],choices[0][0]])
        self.assertEqual(len(regions),2)
        (wire,)=result.face.inner_wires()
        self.assertLess((wire.center()-choices[1][1].center()).length,1.e-7)
        self.assertEqual(BRepTools.UVBounds_s(result.face.wrapped),BRepTools.UVBounds_s(face.wrapped))
        self.assertEqual(result.face.wrapped.Orientation(),face.wrapped.Orientation())
        self.assertAlmostEqual(native_face_area(result.face)-native_face_area(face),sum(map(native_face_area,regions)),places=7)
        self.assertEqual(_brep(face),old)
        with self.assertRaisesRegex(ValueError,'duplicated'):
            untrim_native_loops(body,[choices[0][0],choices[0][0]])

    def test_archive_replay_keeps_reviewed_native_signatures(self):
        graph,surface=fixture()
        choices=native_untrim_choices(graph.results[surface.id])
        step=Feature.create('Two reviewed restorations',UNTRIM_KIND,
                            {'remove':NATIVE_MULTI_UNTRIM,'holes':[choices[i][0] for i in (0,2)]},surface.id)
        built=graph.inserting(len(graph.features),[step])
        with TemporaryDirectory() as loc:
            file=Path(loc,'multi-untrim.fcad')
            save_snapshot(file,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(file),NATIVE_MULTI_UNTRIM_ARCHIVE)
            loaded=load_snapshot(file,include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id),step)
            self.assertEqual(len(loaded.results[step.id].face.inner_wires()),1)

    def test_actual_multiselect_preview_cancel_commit_and_undo(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph,surface=fixture()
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
                self.assertEqual(dialog.loops.count(),3)
                dialog.loops.item(0).setCheckState(QtCore.Qt.Checked)
                self.assertIsNone(dialog.candidate)
                dialog.loops.item(2).setCheckState(QtCore.Qt.Checked)
                self.assertIsNotNone(dialog.candidate,dialog.message.text())
                self.assertIn('selective-untrim-filled-region',plotter.actors)
                self.assertIs(manager.parametric_graph,graph)
                return QtWidgets.QDialog.Accepted if accepted else QtWidgets.QDialog.Rejected
            owner.exec_viewport_tool=run
            return LayoutManager.open_selective_untrim(owner,surface.id,multi=True)
        self.assertFalse(reviewed(False))
        self.assertTrue(reviewed(True))
        step=manager.parametric_graph.features[-1]
        self.assertEqual(step.parameters['remove'],NATIVE_MULTI_UNTRIM)
        self.assertEqual(len(manager.parametric_graph.results[step.id].face.inner_wires()),1)
        self.assertTrue(manager.undo_solid())
