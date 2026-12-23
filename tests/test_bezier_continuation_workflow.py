"""Live beyond-domain Bézier continuation with native trim, units and history."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import build123d as cad
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.content import LayoutManager
from UI.main.polygonal_spline_range_dialog import BezierContinuationDialog,BSplineContinuationDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.bezier_polygon_continuation import (
    BEZIER_POLYGON_CONTINUE_ARCHIVE,BEZIER_POLYGON_CONTINUE_KIND,BSPLINE_POLYGON_CONTINUE,
    BSPLINE_POLYGON_CONTINUE_ARCHIVE,
)
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND
from test_polygonal_spline_range import original
from test_round_face_modifications import _frozen
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def model(*,bspline=False):
    stock=_frozen(cad.Solid.extrude(original(bspline).face,(0.,0.,-3.)))
    graph=FeatureGraph([stock])
    expected=cad.GeomType.BSPLINE if bspline else cad.GeomType.BEZIER
    index=max((i for i,face in enumerate(graph.latest_solid.faces()) if face.geom_type==expected),
              key=lambda i:graph.latest_solid.faces()[i].center().Z)
    extracted=Feature.create('Original polynomial',EXTRACT_SOLID_FACE_KIND,
                             {'face':solid_face_extraction_reference(graph,index)},stock.id)
    return graph.inserting(len(graph.features),[extracted]),extracted


class BezierContinuationWorkflowTest(unittest.TestCase):
    def test_exact_review_cancel_apply_edit_and_undo_preserve_source_and_archive(self):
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
        owner.surface_body_scene=SurfaceBodyScene(plotter)
        owner.surface_body_scene.sync(graph)
        base=graph.results[source.id]

        def review(dialog,accept,*,edit=False):
            self.assertIsInstance(dialog,BezierContinuationDialog)
            self.assertEqual(dialog.count.maximum(),1)
            self.assertTrue(dialog.mode.currentData())
            if edit:
                choice=dialog.choices[dialog.side.currentData()]
                dialog.distance.setText(str(choice.required_mm*.15+choice.outward_mm*.85))
            current=manager.parametric_graph
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            self.assertIn('polygonal-spline-range-preview',plotter.actors)
            self.assertIs(manager.parametric_graph,current)
            dialog.accept() if accept else dialog.reject()
            return dialog.result()

        owner.exec_viewport_tool=lambda dialog:review(dialog,False)
        self.assertFalse(owner.open_polygonal_spline_range(source_id=source.id,continuation=True))
        self.assertIs(manager.parametric_graph,graph)
        owner.exec_viewport_tool=lambda dialog:review(dialog,True)
        self.assertTrue(owner.open_polygonal_spline_range(source_id=source.id,continuation=True),owner.report_status.call_args_list)
        draft=manager.parametric_graph
        op=draft.features[-1]
        self.assertEqual(op.kind,BEZIER_POLYGON_CONTINUE_KIND)
        self.assertEqual(set(op.parameters),{'side','distance'})
        self.assertGreater(draft.results[op.id].face.area,base.face.area)
        self.assertIs(draft.results[source.id],base)
        self.assertIs(draft.latest_solid,graph.latest_solid)
        self.assertNotIn('polygonal-spline-range-preview',plotter.actors)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'bezier-extrapolation.fcad'
            save_snapshot(path,draft.latest_solid,[],[],feature_graph=draft)
            self.assertEqual(archive_version(path),BEZIER_POLYGON_CONTINUE_ARCHIVE)
            *_,restored=load_snapshot(path,include_feature_graph=True)
            self.assertEqual(restored.to_data(),draft.to_data())
            self.assertAlmostEqual(restored.results[op.id].face.area,draft.results[op.id].face.area,places=7)
        owner.exec_viewport_tool=lambda dialog:review(dialog,True,edit=True)
        self.assertTrue(owner.edit_feature_settings(op))
        self.assertGreater(manager.parametric_graph.results[op.id].face.area,draft.results[op.id].face.area)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.parametric_graph.results[op.id].face.area,draft.results[op.id].face.area)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(op.id,manager.parametric_graph.results)


    def test_bspline_ui_explicit_archive_and_edit_do_not_fall_back_to_bezier(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        graph,source=model(bspline=True)
        manager.install_parametric_graph(graph,reset_history=True)
        owner.surface_body_scene=SurfaceBodyScene(plotter)
        owner.surface_body_scene.sync(graph)

        def review(dialog,edited=False):
            self.assertIsInstance(dialog,BSplineContinuationDialog)
            if edited:
                option=dialog.choices[dialog.side.currentData()]
                dialog.distance.setText(str(.25*option.required_mm+.75*option.outward_mm))
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            self.assertIn('polygonal-spline-range-preview',plotter.actors)
            dialog.accept()
            return dialog.result()

        owner.exec_viewport_tool=review
        self.assertTrue(owner.run_browser_command(f'surface_body_bezier_continuation:{source.id}'),
                        owner.report_status.call_args_list)
        built=manager.parametric_graph
        step=built.features[-1]
        self.assertTrue(step.parameters[BSPLINE_POLYGON_CONTINUE])
        self.assertEqual(built.results[step.id].face.geom_type,cad.GeomType.BSPLINE)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'bspline-extrapolation.fcad'
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(path),BSPLINE_POLYGON_CONTINUE_ARCHIVE)
            *_,restored=load_snapshot(path,include_feature_graph=True)
            self.assertEqual(restored.to_data(),built.to_data())
        owner.exec_viewport_tool=lambda dialog:review(dialog,True)
        self.assertTrue(owner.edit_feature_settings(step))
        self.assertGreater(manager.parametric_graph.results[step.id].face.area,built.results[step.id].face.area)
        self.assertTrue(manager.undo_solid())
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(step.id,manager.parametric_graph.results)
