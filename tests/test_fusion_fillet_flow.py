"""Command-first solid edge rounding through the Design ribbon and F shortcut."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtTest, QtWidgets
import pyvista as pv
from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


class FusionFilletFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        owner = self.owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.central_widget = QtWidgets.QWidget()
        owner.window.setCentralWidget(owner.central_widget)
        owner.main_layout = owner.get_main_layout()
        owner.tool_tabs_widgets, owner.command_actions, owner.global_actions = {}, {}, []
        owner.add_timeline = Mock()
        owner.report_status = Mock()
        owner.timeline_preview = None
        owner.settings = Mock()
        owner.settings.value.side_effect = lambda name, default=None, **kwargs: default
        owner.shortcuts, owner.shortcut_registry = [], {}
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        owner.action_manager = manager = ActionManager(plotter)
        owner.add_workspace()
        widgets = QtWidgets.QVBoxLayout(owner.render_container)
        owner.plotter = QtWidgets.QWidget()
        owner.plotter.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.search = QtWidgets.QLineEdit()
        widgets.addWidget(self.search)
        widgets.addWidget(owner.plotter, 1)
        owner.operation_panel = QtWidgets.QFrame()
        panel = QtWidgets.QVBoxLayout(owner.operation_panel)
        owner.operation_title = QtWidgets.QToolButton()
        panel.addWidget(owner.operation_title)
        owner.operation_scroll = QtWidgets.QScrollArea()
        owner.operation_content = QtWidgets.QWidget()
        owner.operation_scroll.setWidget(owner.operation_content)
        QtWidgets.QVBoxLayout(owner.operation_content)
        panel.addWidget(owner.operation_scroll)
        widgets.addWidget(owner.operation_panel)
        owner.operation_panel.hide()
        owner.active_operation_dialog = None
        owner.register_design_shortcuts()
        feature = Feature.create('Block', 'primitive', {'type': 'box', 'dimensions': [10, 8, 6]})
        manager.install_parametric_graph(FeatureGraph([feature]), reset_history=True)
        handles = patch('UI.main.extrude_dialog.create_operation_handles', return_value=None)
        handles.start()
        self.addCleanup(handles.stop)
        self.addCleanup(self.close_dialog)
        owner.window.resize(1000, 620)
        owner.window.show()
        owner.window.activateWindow()
        self.app.processEvents()

    def close_dialog(self):
        if self.owner.active_operation_dialog is not None:
            self.owner.active_operation_dialog.reject()

    def press_f(self, target):
        target.setFocus()
        self.app.processEvents()
        QtTest.QTest.keyClick(target, QtCore.Qt.Key_F)

    def test_command_first_pick_preview_apply_and_undo(self):
        owner, manager = self.owner, self.owner.action_manager
        original = manager.current_part
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.kind, 'fillet_selected')
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        self.assertIn('edges', dialog.message.text())
        manager._edge_at_cursor = Mock(return_value=0)
        manager._on_click()
        self.assertEqual(dialog.edge_indices, [0])
        ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
        self.assertTrue(ok.isEnabled())
        self.assertLess(dialog.result_shape.volume, original.volume)
        self.assertIn('extrude_preview', manager.plotter.actors)
        self.assertIn('fillet_input_edges', manager.plotter.actors)
        self.assertTrue(manager.plotter.actors['main_part'].GetVisibility())
        self.assertIs(manager.current_part, original)
        self.assertFalse(manager.graph_undo)

        dialog.controls['value'].setValue(0)
        dialog.flush_preview()
        self.assertFalse(ok.isEnabled())
        self.assertNotIn('extrude_preview', manager.plotter.actors)
        dialog.controls['value'].setValue(.75)
        dialog.flush_preview()
        self.assertTrue(ok.isEnabled())
        ok.click()
        self.assertIsNone(owner.active_operation_dialog)
        self.assertEqual(len(manager.graph_undo), 1)
        fillet = manager.parametric_graph.features[-1]
        self.assertEqual(fillet.kind, 'fillet')
        self.assertEqual(len(fillet.parameters['edges']), 1)
        self.assertNotIn('fillet_input_edges', manager.plotter.actors)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.current_part.volume, original.volume)

    def test_preselection_toggle_clear_and_cancel_restore_source(self):
        owner, manager = self.owner, self.owner.action_manager
        original = manager.current_part
        actor = manager.plotter.actors['main_part']
        original_opacity = actor.GetProperty().GetOpacity()
        manager.selected_edge_indices = {0}
        manager.redraw_selected_edges(render=False)
        old_marker = manager.edge_selection_actors[0]
        self.press_f(owner.plotter)
        dialog = owner.active_operation_dialog
        self.assertEqual(dialog.edge_indices, [0])
        self.assertIsNotNone(dialog.result_shape)
        self.assertFalse(old_marker.GetVisibility())
        manager._edge_at_cursor = Mock(return_value=0)
        manager._on_click()
        self.assertEqual(dialog.edge_indices, [])
        self.assertIsNone(dialog.result_shape)
        manager._on_click()
        dialog.clear_edge_pick()
        self.assertEqual(dialog.edge_indices, [])
        manager._on_click()
        dialog.reject()
        self.assertIsNone(owner.active_operation_dialog)
        self.assertIs(manager.current_part, original)
        self.assertEqual(manager.selected_edge_indices, {0})
        self.assertTrue(old_marker.GetVisibility())
        self.assertAlmostEqual(actor.GetProperty().GetOpacity(), original_opacity)
        self.assertNotIn('extrude_preview', manager.plotter.actors)
        self.assertFalse(manager.graph_undo)

    def test_text_focus_and_sketch_mode_do_not_open_solid_fillet(self):
        self.press_f(self.search)
        self.assertEqual(self.search.text(), 'f')
        self.assertIsNone(self.owner.active_operation_dialog)
        self.owner.action_manager.sketch_editing = True
        self.press_f(self.owner.plotter)
        self.assertIsNone(self.owner.active_operation_dialog)


if __name__ == '__main__':
    unittest.main()
