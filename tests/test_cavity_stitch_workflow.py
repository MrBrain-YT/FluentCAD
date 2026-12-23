"""One exact cavity solid through viewport review, Timeline and archive."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

import build123d as cad
from PySide6 import QtWidgets
import pyvista as pv

from UI.main.content import LayoutManager
from UI.main.manifold_stitch_dialog import ManifoldStitchDialog
from UI.model.ActionManager import ActionManager
from UI.model.cavity_surface_stitch import CAVITY_STITCH_ARCHIVE,CAVITY_STITCH_MODE
from UI.model.closed_surface_stitch import CLOSED_STITCH_KIND
from UI.model.extract_solid_face import solid_face_extraction_reference
from UI.model.feature_graph import Feature,FeatureGraph,feature_dependencies
from UI.model.snapshot import load_snapshot,save_snapshot
from UI.model.surface_body import EXTRACT_SOLID_FACE_KIND
from test_cavity_surface_stitch import fixture
from test_round_face_modifications import _frozen
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def model():
    exterior,left,right=fixture()
    stock=_frozen(exterior.cut(left,right))
    graph=FeatureGraph([stock])
    steps=tuple(Feature.create(f'Native face {i+1}',EXTRACT_SOLID_FACE_KIND,
                              {'face':solid_face_extraction_reference(graph,i)},stock.id)
                for i in range(len(graph.latest_solid.faces())))
    return graph.inserting(len(graph.features),steps),tuple(step.id for step in steps)


class CavityStitchWorkflowTest(unittest.TestCase):
    def test_timeline_keeps_stock_and_every_source_then_suppression_blocks_only_new_body(self):
        graph,ids=model()
        self.assertEqual(len(ids),18)
        step=Feature.create('Nested closed shells',CLOSED_STITCH_KIND,
                            {'base_id':graph.latest_solid_id,'mode':CAVITY_STITCH_MODE,'surface_ids':list(ids[1:])},ids[0])
        self.assertEqual(feature_dependencies(step),{graph.latest_solid_id,*ids})
        built=graph.inserting(len(graph.features),[step])
        originals=graph.latest_solid.solids()
        self.assertEqual(len(built.latest_solid.solids()),2)
        self.assertTrue(built.latest_solid.solids()[0].is_same(originals[0]))
        solid=built.latest_solid.solids()[-1]
        self.assertEqual(len(solid.shells()),3)
        self.assertAlmostEqual(solid.volume,3660.,places=6)
        self.assertFalse(solid.is_inside((-4,0,0)))
        self.assertTrue(solid.is_inside((0,0,0)))
        for identity in ids:
            self.assertIs(graph.results[identity],built.results[identity])
        blocked=built.with_suppression([ids[4]],True)
        self.assertIn(step.id,blocked.blocked)
        self.assertIs(blocked.latest_solid,graph.latest_solid)
        with tempfile.TemporaryDirectory() as directory:
            locate=Path(directory)/'closed-cavities.fcad'
            save_snapshot(locate,built.latest_solid,[],[],feature_graph=built)
            self.assertEqual(archive_version(locate),CAVITY_STITCH_ARCHIVE)
            *_,reopened=load_snapshot(locate,include_feature_graph=True)
            self.assertEqual(reopened.to_data(),built.to_data())
            self.assertEqual(len(reopened.latest_solid.solids()[-1].shells()),3)

    def test_docked_review_shows_cavity_overlay_cancel_and_one_undo(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        graph,ids=model()
        manager=owner.action_manager=ActionManager(plotter)
        manager.install_parametric_graph(graph,reset_history=True)

        def review(dialog,accept):
            self.assertIsInstance(dialog,ManifoldStitchDialog)
            self.assertTrue(dialog.cavities)
            self.assertIn('2 cavities',dialog.message.text())
            dialog.show_preview.setChecked(True)
            self.assertIn('closed-manifold-stitch-preview',plotter.actors)
            self.assertIn('cavity-stitch-inner-preview',plotter.actors)
            self.assertIs(manager.parametric_graph,graph)
            dialog.accept() if accept else dialog.reject()
            return dialog.result()

        owner.exec_viewport_tool=lambda dialog:review(dialog,False)
        self.assertFalse(owner.open_cavity_stitch(surface_ids=ids))
        self.assertIs(manager.parametric_graph,graph)
        self.assertNotIn('cavity-stitch-inner-preview',plotter.actors)
        owner.exec_viewport_tool=lambda dialog:review(dialog,True)
        self.assertTrue(owner.open_cavity_stitch(surface_ids=ids),owner.report_status.call_args_list)
        operation=manager.parametric_graph.features[-1]
        self.assertEqual(operation.parameters['mode'],CAVITY_STITCH_MODE)
        self.assertNotIn('cavity-stitch-inner-preview',plotter.actors)
        self.assertEqual(len(manager.current_part.solids()[-1].shells()),3)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(operation.id,manager.parametric_graph.results)
