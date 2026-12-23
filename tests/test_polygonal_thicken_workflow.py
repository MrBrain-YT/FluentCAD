"""Normal polygonal Thicken in the live dialog, batch review and exact archive."""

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
from UI.model.feature_graph import Feature
from UI.model.model_parameter_fields import model_parameter_fields
from UI.model.polygonal_spline_thicken import POLYGON_SPLINE_THICKEN_ARCHIVE,POLYGON_SPLINE_THICKEN_KIND
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import THICKEN_KIND
from UI.model.surface_thicken_review import build_thicken_review,thicken_sources
from test_polygonal_offset_workflow import model
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


class PolygonalThickenWorkflowTest(unittest.TestCase):
    def test_one_atomic_mixed_batch_keeps_stock_and_saves_native_polygon_recipe(self):
        graph,triangle=model()
        plane=Feature.create('Planar face','offset_surface',{
            'face':{'version':1,'body_id':'unused'},'distance':0.,
        },graph.latest_solid_id)
        from UI.model.surface_body import planar_face_reference

        solid=graph.latest_solid
        # A planar body is useful for proving coexistence with existing recipes,
        # so construct it from a separate authentic planar stock face.
        stock=Feature.create('Box','primitive',{'type':'box','dimensions':[8.,6.,4.]})
        graph=graph.inserting(len(graph.features),[stock])
        parent,ref=planar_face_reference(graph,0)
        plane=Feature.create('Planar face','offset_surface',{'face':ref,'distance':0.},parent)
        graph=graph.inserting(len(graph.features),[plane])
        plans=thicken_sources(graph,[plane.id,triangle.id])
        self.assertEqual({plan.geometry for plan in plans},{'Planar','Polygonal spline'})
        result=build_thicken_review(graph,plans,(.12,.25),('Triangle wall','Planar wall'),True)
        built=result.graph
        self.assertEqual({step.kind for step in result.features},{POLYGON_SPLINE_THICKEN_KIND,THICKEN_KIND})
        originals=graph.latest_solid.solids()
        self.assertTrue(all(a.is_same(b) for a,b in zip(originals,built.latest_solid.solids())))
        self.assertEqual(len(built.latest_solid.solids()),len(originals)+2)
        polygon=next(step for step in result.features if step.kind==POLYGON_SPLINE_THICKEN_KIND)
        self.assertEqual([(field.key,field.dimension) for field in model_parameter_fields(polygon)],[('thickness','length')])
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'polygon-wall.fcad'
            save_snapshot(path,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(path),POLYGON_SPLINE_THICKEN_ARCHIVE)
            *_,restored=load_snapshot(path,include_feature_graph=True)
            self.assertEqual(restored.to_data(),built.to_data())
            self.assertEqual(restored.body_names[restored.latest_solid_id],built.body_names[built.latest_solid_id])

    def test_live_polygon_dialog_preview_cancel_edit_and_one_undo(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        graph,triangle=model()
        manager.install_parametric_graph(graph,reset_history=True)
        before=graph.latest_solid

        def review(dialog,value,accept):
            self.assertIsInstance(dialog,PolygonalSplineThickenDialog)
            dialog.distance.setText(str(value))
            dialog.update_preview()
            self.assertIsNotNone(dialog.candidate,dialog.message.text())
            self.assertIn('spline-thicken-preview',plotter.actors)
            if accept:
                dialog.accept()
            else:
                dialog.reject()
            return dialog.result()

        owner.exec_viewport_tool=lambda dialog:review(dialog,.14,False)
        self.assertFalse(owner.open_thicken_surface(surface_id=triangle.id))
        self.assertIs(manager.parametric_graph,graph)
        self.assertNotIn('spline-thicken-preview',plotter.actors)
        owner.exec_viewport_tool=lambda dialog:review(dialog,.14,True)
        self.assertTrue(owner.open_thicken_surface(surface_id=triangle.id),owner.report_status.call_args_list)
        op=manager.parametric_graph.features[-1]
        self.assertEqual(op.kind,POLYGON_SPLINE_THICKEN_KIND)
        self.assertTrue(manager.current_part.solids()[0].is_same(before.solids()[0]))
        first=manager.current_part.solids()[-1].volume
        owner.exec_viewport_tool=lambda dialog:review(dialog,-.1,True)
        self.assertTrue(owner.edit_feature_settings(op),owner.report_status.call_args_list)
        self.assertLess(manager.current_part.solids()[-1].volume,first)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.solids()[-1].volume,first,places=6)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(op.id,manager.parametric_graph.results)
