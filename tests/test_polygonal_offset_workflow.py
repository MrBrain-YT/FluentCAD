"""Offset polygonal spline surfaces and solid faces through the existing command."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import build123d as cad
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.content import LayoutManager
from UI.main.offset_surface_dialog import PolygonalSplineOffsetDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature
from UI.model.freeform_surface_offset import freeform_solid_reference
from UI.model.polygonal_spline_offset import (
    POLYGON_SPLINE_OFFSET_ARCHIVE,POLYGON_SPLINE_OFFSET_KIND,certified_polygonal_offset,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import BOUNDARY_PATCH_KIND,boundary_patch_references
from UI.model.triangular_patch import TRIANGULAR_PATCH_BOUNDARY
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_triangular_spatial_patch import stock


def model():
    base,rim=stock()
    parent,refs=boundary_patch_references(base,rim)
    step=Feature.create('Native triangle',BOUNDARY_PATCH_KIND,{'edges':refs,TRIANGULAR_PATCH_BOUNDARY:True},parent)
    return base.inserting(len(base.features),[step]),step


class PolygonalOffsetWorkflowTest(unittest.TestCase):
    def test_solid_face_body_local_reference_and_snapshot_replay(self):
        graph,_=model()
        solid=graph.latest_solid
        index=max((i for i,f in enumerate(solid.faces()) if f.geom_type==cad.GeomType.BEZIER),
                  key=lambda i:solid.faces()[i].center().Z)
        parent,ref=freeform_solid_reference(graph,index,certify=certified_polygonal_offset)
        feature=Feature.create('Offset solid polygon',POLYGON_SPLINE_OFFSET_KIND,
                               {'face':ref,'distance':'.15 mm'},parent)
        result=graph.inserting(len(graph.features),[feature])
        self.assertIs(result.latest_solid,solid)
        self.assertEqual(result.results[feature.id].face.geom_type,cad.GeomType.OFFSET)
        self.assertEqual(len(result.results[feature.id].face.edges()),3)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'offset-polygonal.fcad'
            save_snapshot(path,result.latest_solid,[],[],feature_graph=result)
            self.assertEqual(archive_version(path),POLYGON_SPLINE_OFFSET_ARCHIVE)
            *_,restored=load_snapshot(path,include_feature_graph=True)
            self.assertEqual(restored.to_data(),result.to_data())
            self.assertEqual(len(restored.results[feature.id].face.edges()),3)

    def test_browser_side_review_cancel_then_parametric_edit_and_undo(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        graph,polygon=model()
        manager=owner.action_manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)

        def review(dialog,accept,value):
            self.assertIsInstance(dialog,PolygonalSplineOffsetDialog)
            dialog.distance.setText(str(value))
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            before=manager.parametric_graph
            dialog.accept() if accept else dialog.reject()
            self.assertIs(manager.parametric_graph,before)
            return dialog.result()

        owner.exec_viewport_tool=lambda dialog:review(dialog,False,.15)
        self.assertFalse(owner.open_offset_surface(surface_id=polygon.id))
        self.assertIs(manager.parametric_graph,graph)
        owner.exec_viewport_tool=lambda dialog:review(dialog,True,.15)
        self.assertTrue(owner.open_offset_surface(surface_id=polygon.id),owner.report_status.call_args_list)
        op=manager.parametric_graph.features[-1]
        self.assertEqual(op.kind,POLYGON_SPLINE_OFFSET_KIND)
        self.assertEqual(len(manager.parametric_graph.results[op.id].face.edges()),3)
        original_area=manager.parametric_graph.results[op.id].face.area
        owner.exec_viewport_tool=lambda dialog:review(dialog,True,-.15)
        self.assertTrue(owner.edit_feature_settings(op),owner.report_status.call_args_list)
        self.assertNotAlmostEqual(manager.parametric_graph.results[op.id].face.area,original_area,places=4)
        self.assertIs(manager.current_part,graph.latest_solid)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.parametric_graph.results[op.id].face.area,original_area)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(op.id,manager.parametric_graph.results)
