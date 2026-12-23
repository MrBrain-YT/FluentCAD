"""Thicken preserves through holes through reviewed New Body and snapshot replay."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import build123d as cad
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.offset_surface_dialog import PolygonalSplineThickenDialog
from UI.model.ActionManager import ActionManager
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature,FeatureGraph
from UI.model.polygonal_spline_thicken import (
    POLYGON_SPLINE_THICKEN_KIND,PRESERVE_POLYGON_THICKEN_ARCHIVE,PRESERVE_POLYGON_THICKEN_HOLES,
)
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND
from UI.model.surface_thicken_review import build_thicken_review,thicken_sources
from test_polygonal_spline_thicken_holes import wall_source
from test_round_face_modifications import _frozen
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def model():
    stock=_frozen(cad.Solid.extrude(wall_source(),(0.,0.,-4.)))
    base=FeatureGraph([stock])
    index=max((i for i,face in enumerate(base.latest_solid.faces()) if face.geom_type==cad.GeomType.BEZIER),
              key=lambda i:base.latest_solid.faces()[i].center().Z)
    step=Feature.create('Perforated polygon',EXTRACT_SOLID_FACE_KIND,
                        {'face':solid_face_extraction_reference(base,index)},stock.id)
    return base.inserting(len(base.features),[step]),step


class PolygonalThickenHolesWorkflowTest(unittest.TestCase):
    def test_review_recipe_preserves_hole_mode_and_exact_archive(self):
        base,source=model()
        planned=thicken_sources(base,[source.id])
        result=build_thicken_review(base,planned,[.13],['Perforated wall'],False)
        feature,=result.features
        self.assertEqual(feature.kind,POLYGON_SPLINE_THICKEN_KIND)
        self.assertTrue(feature.parameters[PRESERVE_POLYGON_THICKEN_HOLES])
        final=result.graph.latest_solid.solids()
        self.assertEqual(len(final),2)
        self.assertTrue(final[0].is_same(base.latest_solid.solids()[0]))
        self.assertEqual(len([face for face in final[1].faces() if len(face.inner_wires())==2]),2)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'polygonal-through-wall.fcad'
            save_snapshot(path,result.graph.latest_solid,[],[],feature_graph=result.graph)
            self.assertEqual(archive_version(path),PRESERVE_POLYGON_THICKEN_ARCHIVE)
            *_, restored=load_snapshot(path,include_feature_graph=True)
            self.assertEqual(restored.to_data(),result.graph.to_data())
            self.assertEqual(len([face for face in restored.latest_solid.solids()[-1].faces()
                                  if len(face.inner_wires())==2]),2)

    def test_live_preview_review_retains_two_holes_edit_replays_and_undo_is_atomic(self):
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

        def review(dialog,value):
            self.assertIsInstance(dialog,PolygonalSplineThickenDialog)
            dialog.distance.setText(str(value))
            dialog.update_preview()
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            self.assertIn('spline-thicken-preview',plotter.actors)
            dialog.accept()
            return dialog.result()

        owner.exec_viewport_tool=lambda dialog:review(dialog,.16)
        self.assertTrue(owner.open_thicken_surface(surface_id=source.id),owner.report_status.call_args_list)
        step=manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[PRESERVE_POLYGON_THICKEN_HOLES])
        first=manager.current_part.solids()[-1].volume
        owner.exec_viewport_tool=lambda dialog:review(dialog,-.1)
        self.assertTrue(owner.edit_feature_settings(step),owner.report_status.call_args_list)
        self.assertLess(manager.current_part.solids()[-1].volume,first)
        self.assertNotIn('spline-thicken-preview',plotter.actors)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.solids()[-1].volume,first,places=6)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(step.id,manager.parametric_graph.results)
