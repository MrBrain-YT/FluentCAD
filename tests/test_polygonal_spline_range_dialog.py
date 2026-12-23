"""Polygonal spline end-to-end range edit including review, redo and reopen."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import build123d as cad
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.polygonal_spline_range_dialog import PolygonalSplineRangeDialog
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.model_parameter_fields import model_parameter_fields
from UI.model.polygonal_spline_range import POLYGON_SPLINE_SIDE_ARCHIVE, POLYGON_SPLINE_SIDE_KIND, polygonal_spline_sides
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND
from test_polygonal_spline_range import original
from test_round_face_modifications import _frozen
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def model():
    cap=original(True).face
    solid=_frozen(cad.Solid.extrude(cap,(0.,0.,-3.)))
    base=FeatureGraph([solid],{'travel':'0.2 mm'})
    index=max((i for i,face in enumerate(base.latest_solid.faces()) if face.geom_type==cad.GeomType.BSPLINE),
              key=lambda i:base.latest_solid.faces()[i].center().Z)
    source=Feature.create('Native polygon',EXTRACT_SOLID_FACE_KIND,{'face':solid_face_extraction_reference(base,index)},solid.id)
    return base.inserting(len(base.features),[source]),source


class PolygonalSplineRangeDialogTest(unittest.TestCase):
    def test_named_polygon_edit_keeps_exact_parent_and_exposes_parametric_length(self):
        graph,source=model()
        surface=graph.results[source.id]
        side=next(choice for choice in polygonal_spline_sides(surface) if choice.outward_mm>.5)
        op=Feature.create('Extend side',POLYGON_SPLINE_SIDE_KIND,
                          {'side':side.reference(),'distance':'travel','outward':True},source.id)
        result=graph.inserting(len(graph.features),[op])
        self.assertEqual(feature_dependencies(op),{source.id})
        self.assertEqual([(field.key,field.dimension) for field in model_parameter_fields(op)],[('distance','length')])
        self.assertIs(result.results[source.id],surface)
        self.assertIs(result.latest_solid,graph.latest_solid)
        first=result.results[op.id].strip.area
        result.set_parameters({'travel':'0.35 mm'})
        self.assertGreater(result.results[op.id].strip.area,first)
        with TemporaryDirectory() as directory:
            path=Path(directory)/'bounded-spline-adjustment.fcad'
            save_snapshot(path,result.latest_solid,[],[],feature_graph=result)
            self.assertEqual(archive_version(path),POLYGON_SPLINE_SIDE_ARCHIVE)
            *_, restored=load_snapshot(path,include_feature_graph=True)
            self.assertEqual(restored.to_data(),result.to_data())
            self.assertAlmostEqual(restored.results[op.id].strip.area,result.results[op.id].strip.area,places=6)

    def test_live_projection_strip_cancel_commit_reedit_and_undo(self):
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

        def review(dialog,*,commit=False,edit=False):
            self.assertIsInstance(dialog,PolygonalSplineRangeDialog)
            if edit:
                self.assertFalse(dialog.mode.currentData())
                dialog.distance.setText('0.12')
            else:
                dialog.mode.setCurrentIndex(1)
                dialog.distance.setText('0.2')
            dialog.preview_button.click()
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            self.assertIn('polygonal-spline-range-preview',plotter.actors)
            self.assertIn('polygonal-spline-side-target',plotter.actors)
            prior=manager.parametric_graph
            dialog.accept() if commit else dialog.reject()
            self.assertIs(manager.parametric_graph,prior)
            return dialog.result()

        owner.exec_viewport_tool=review
        self.assertFalse(owner.open_polygonal_spline_range(source_id=source.id))
        self.assertIs(manager.parametric_graph,graph)
        self.assertNotIn('polygonal-spline-range-preview',plotter.actors)
        owner.exec_viewport_tool=lambda dialog:review(dialog,commit=True)
        self.assertTrue(owner.open_polygonal_spline_range(source_id=source.id),owner.report_status.call_args_list)
        step=manager.parametric_graph.features[-1]
        self.assertEqual(step.kind,POLYGON_SPLINE_SIDE_KIND)
        self.assertFalse(step.parameters['outward'])
        first=manager.parametric_graph.results[step.id].face.area
        owner.exec_viewport_tool=lambda dialog:review(dialog,commit=True, edit=True)
        self.assertTrue(owner.edit_feature_settings(step),owner.report_status.call_args_list)
        self.assertGreater(manager.parametric_graph.results[step.id].face.area,first)
        self.assertNotIn('polygonal-spline-range-preview',plotter.actors)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.parametric_graph.results[step.id].face.area,first,places=6)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(step.id,manager.parametric_graph.results)
