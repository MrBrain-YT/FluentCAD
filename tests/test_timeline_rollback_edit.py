"""Edit an earlier operation from preview without truncating later features."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import pyvista as pv
from PySide6 import QtCore, QtWidgets
from UI.main.content import LayoutManager
from UI.main.feature_editor import FeatureEditor
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


class TimelineRollbackEditTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def layout(self):
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        viewport = QtWidgets.QWidget(owner.window)
        owner.window.setCentralWidget(viewport)
        owner.main_layout = QtWidgets.QVBoxLayout(viewport)
        owner.timeline_preview = None
        owner.tool_tabs = QtWidgets.QTabWidget(viewport)
        owner.model_commands = QtWidgets.QWidget(viewport)
        owner.model_browser = ModelBrowser(viewport)
        owner.shortcuts = []
        owner.escape_shortcut = None
        owner.operation_panel = QtWidgets.QWidget(viewport)
        owner.operation_content = QtWidgets.QWidget(owner.operation_panel)
        owner.show_operation_panel = QtWidgets.QVBoxLayout(owner.operation_content).addWidget
        manager = owner.action_manager = ActionManager(plotter)
        base = Feature.create('Box', 'primitive', {'type': 'box', 'dimensions': [2, 3, 4]})
        datum = Feature.create('Plane', 'datum_plane', {'origin': [0, 0, 1]})
        final = Feature.create('Scale', 'scale', {'factor': 2}, base.id)
        graph = FeatureGraph([base, datum, final])
        manager.install_parametric_graph(graph)
        owner.add_timeline()
        manager.timeline_callback = owner.refresh_timeline
        owner.refresh_timeline()
        return owner, base, final

    def test_double_click_then_cancel_returns_to_previous_marker(self):
        owner, base, _ = self.layout()
        graph = owner.action_manager.parametric_graph
        original = graph.to_data()
        undo = owner.action_manager.graph_undo.copy()
        owner.move_history_marker(2)
        owner.inspect_timeline_entry(owner.timeline_widget.item(1))
        dialog = owner.active_operation_dialog
        self.assertIsInstance(dialog, FeatureEditor)
        self.assertEqual(dialog.feature.id, base.id)
        self.assertIsNone(owner.timeline_preview)
        dialog.fields[('dimensions', 0)][0].setText('6')
        dialog.reject()
        self.assertIsNotNone(owner.timeline_preview)
        self.assertEqual(owner.timeline_widget.marker_row, 2)
        self.assertEqual(owner.timeline_preview.solid_id, base.id)
        self.assertIs(owner.action_manager.parametric_graph, graph)
        self.assertEqual(graph.to_data(), original)
        self.assertEqual(owner.action_manager.graph_undo, undo)
        owner.move_history_marker(3)

    def test_context_edit_rebuilds_later_geometry_and_keeps_one_undo_step(self):
        owner, base, final = self.layout()
        manager = owner.action_manager
        original = manager.parametric_graph.to_data()
        ids = [f.id for f in manager.parametric_graph.features]
        undo = len(manager.graph_undo)
        initial_volume = manager.current_part.volume
        owner.move_history_marker(2)
        target = owner.timeline_widget.item(1)

        def activate(menu, _position):
            next(action for action in menu.actions() if action.objectName() == 'timelineEditFeature').trigger()

        with patch.object(owner, 'execute_timeline_menu', activate):
            owner.history_preview_context_menu(target, QtCore.QPoint())
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.feature.id, base.id)
        dialog.fields[('dimensions', 0)][0].setText('4')
        dialog.accept()
        self.assertIsNone(owner.timeline_preview)
        self.assertEqual(owner.timeline_widget.marker_row, 3)
        self.assertEqual([f.id for f in manager.parametric_graph.features], ids)
        self.assertEqual(manager.parametric_graph.latest_solid_id, final.id)
        self.assertAlmostEqual(manager.current_part.volume, 2 * initial_volume)
        self.assertEqual(len(manager.graph_undo), undo + 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original)

    def test_future_and_unavailable_features_do_not_offer_an_editor(self):
        owner, _, _ = self.layout()
        owner.move_history_marker(1)
        self.assertIsNone(owner.preview_edit_target(owner.timeline_widget.item(3)))
        self.assertIsNone(owner.preview_edit_target(owner.timeline_widget.item(0)))
        owner.move_history_marker(3)


if __name__ == '__main__':
    unittest.main()
