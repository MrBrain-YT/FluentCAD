"""Independent closed Stitch preview shows separate verified result bodies."""

import unittest
from unittest.mock import Mock

import pyvista as pv
from PySide6 import QtCore,QtWidgets

from UI.main.content import LayoutManager
from UI.main.manifold_stitch_dialog import ManifoldStitchDialog
from UI.model.ActionManager import ActionManager
from UI.model.independent_surface_stitch import INDEPENDENT_STITCH_MODE
from test_independent_surface_stitch import model
from test_sketch_scene_constraints import dispose_viewport_test_widget


class IndependentStitchWorkflowTest(unittest.TestCase):
    def test_preview_distinguishes_shell_groups_filters_rows_and_one_undo(self):
        app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plotter=pv.Plotter(off_screen=True,window_size=(460,360))
        self.addCleanup(plotter.close)
        owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        owner.plotter=plotter
        owner.report_status=Mock()
        manager=owner.action_manager=ActionManager(plotter)
        graph,ids=model()
        manager.install_parametric_graph(graph,reset_history=True)

        def review(dialog,accept):
            self.assertIsInstance(dialog,ManifoldStitchDialog)
            self.assertTrue(dialog.independent)
            self.assertIn('2 separate solids',dialog.message.text())
            dialog.show_preview.setChecked(True)
            for i in range(2):
                self.assertIn(f'independent-stitch-preview-{i}',plotter.actors)
            dialog.find.setText('Stock face 1')
            self.assertEqual(tuple(dialog.selection()),ids)
            self.assertTrue(dialog.rows[ids[3]].isHidden())
            dialog.rows[ids[3]].setCheckState(QtCore.Qt.Unchecked)
            dialog.refresh()
            self.assertIsNone(dialog.candidate)
            self.assertNotIn('independent-stitch-preview-0',plotter.actors)
            dialog.rows[ids[3]].setCheckState(QtCore.Qt.Checked)
            self.assertTrue(dialog.refresh(),dialog.message.text())
            dialog.accept() if accept else dialog.reject()
            return dialog.result()

        owner.exec_viewport_tool=lambda dialog:review(dialog,False)
        self.assertFalse(owner.open_independent_stitch(surface_ids=ids))
        self.assertIs(manager.parametric_graph,graph)
        self.assertNotIn('independent-stitch-preview-0',plotter.actors)
        owner.exec_viewport_tool=lambda dialog:review(dialog,True)
        self.assertTrue(owner.open_independent_stitch(surface_ids=ids),owner.report_status.call_args_list)
        step=manager.parametric_graph.features[-1]
        self.assertEqual(step.parameters['mode'],INDEPENDENT_STITCH_MODE)
        self.assertEqual(len(manager.current_part.solids()),4)
        self.assertNotIn('independent-stitch-preview-1',plotter.actors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.current_part.solids()),2)
        self.assertNotIn(step.id,manager.parametric_graph.results)
