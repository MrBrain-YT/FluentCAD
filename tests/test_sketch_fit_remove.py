"""Refit one independent spline without removing any referenced geometry."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from test_sketch_fit_insert import POINTS, source
from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.constraints import fit_spline
from UI.model.sketch_fit_insert import insert_fit_point, remove_fit_point, removable_fit_point_candidates
from UI.model.snapshot import load_snapshot, save_snapshot


class SketchFitRemoveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_removing_an_inserted_fit_point_restores_exact_shape(self):
        sketch, original = source()
        augmented, name = insert_fit_point(original, sketch.id, 0, 1, .53)
        self.assertEqual(removable_fit_point_candidates(augmented, sketch.id, name), (0,))
        restored = remove_fit_point(augmented, sketch.id, 0, name)
        state = restored.results[sketch.id]
        self.assertNotIn(name, state.constraint_status.points)
        curve = fit_spline(state.tools[0].points, state.tools[0].fit_parameters)
        values = np.linspace(0., 4., 53)
        np.testing.assert_allclose(curve(values)[:, :2], fit_spline(POINTS)(values), atol=1e-8)
        self.assertIn(name, augmented.results[sketch.id].constraint_status.points)

    def test_still_referenced_and_terminal_points_are_rejected_without_changes(self):
        sketch, graph = source({'constraints': [{'kind': 'fixed', 'entities': ['c'], 'value': POINTS[2]}]})
        before = graph.to_data()
        self.assertFalse(removable_fit_point_candidates(graph, sketch.id, 'a'))
        with self.assertRaisesRegex(ValueError, 'interior fit point'):
            remove_fit_point(graph, sketch.id, 0, 'a')
        with self.assertRaisesRegex(ValueError, 'references this fit point'):
            remove_fit_point(graph, sketch.id, 0, 'c')
        self.assertEqual(graph.to_data(), before)

    def test_native_menu_previews_cancel_undo_redo_and_reopen(self):
        sketch, graph = source()
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch.id, draft_graph=graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.window = QtWidgets.QWidget()
        self.addCleanup(owner.window.close)
        owner.start_sketch_move_command = lambda: None
        manager.set_history_selection([('point', 'c')])
        menu = QtWidgets.QMenu(owner.window)
        owner.add_sketch_context_items(menu)
        action = next(item for item in menu.actions() if item.text() == 'Remove Spline Fit Point…')
        before = manager.history_edit_graph.to_data()

        def respond(answer):
            def check_preview(*_args):
                self.assertEqual(manager.history_edit_graph.to_data(), before)
                self.assertNotIn('c', manager.history_point_actors)
                self.assertEqual(len(manager.history_segment_actors), 3)
                return answer
            return check_preview

        with patch.object(QtWidgets.QMessageBox, 'question', side_effect=respond(QtWidgets.QMessageBox.No)):
            action.trigger()
        self.assertEqual(manager.history_edit_graph.to_data(), before)
        self.assertIn('c', manager.history_point_actors)
        self.assertFalse(manager._constraint_changes)
        with patch.object(QtWidgets.QMessageBox, 'question', side_effect=respond(QtWidgets.QMessageBox.Yes)):
            action.trigger()
        changed = manager.history_edit_graph
        self.assertNotIn('c', manager.history_point_actors)
        self.assertEqual(len(manager._constraint_changes), 1)
        self.assertTrue(manager.undo_solid())
        self.assertIn('c', manager.history_point_actors)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), changed.to_data())
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'refit.fcad'
            save_snapshot(path, None, [], [], feature_graph=changed)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(loaded.to_data(), changed.to_data())


if __name__ == '__main__':
    unittest.main()
