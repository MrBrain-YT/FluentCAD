"""Insert exact STEP solids into the active parametric document through the File command."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import build123d as cad
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from test_parts_list import host_viewport_forms
from test_sketch_scene_constraints import dispose_viewport_test_widget


class HostedStepImportTest(unittest.TestCase):
    def test_file_import_cancel_stale_and_exact_independent_bodies_with_undo_and_reopen(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        source = Path(directory.name) / 'fixture.step'
        self.assertTrue(cad.export_step(cad.Compound([cad.Pos(20, 0, 0) * cad.Box(1, 2, 3),
                                                    cad.Pos(40, 0, 0) * cad.Box(2, 3, 5)]), source))
        original_bytes = source.read_bytes()
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget, owner.window)
        host_viewport_forms(owner)
        owner.plotter = plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = owner.action_manager = ActionManager(plotter)
        manager.timeline_callback = lambda: owner.model_browser.refresh(manager)
        seed = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [3, 3, 3]})
        graph = FeatureGraph([seed])
        manager.install_parametric_graph(graph, reset_history=True)
        owner.documents = SimpleNamespace(current=object(), tab_bar=None)
        owner.report_status = Mock()
        owner.settings = None
        owner.global_actions = []
        owner.tool_tabs_widgets = {}
        owner.file_menu = QtWidgets.QMenu(owner.window)
        ribbon = owner.create_solid_tab()
        self.addCleanup(dispose_viewport_test_widget, ribbon)
        action = next(a for a in owner.file_menu.actions() if a.text() == 'Import STEP as new body')
        app.processEvents()
        errors = []

        def run(choice, stale=False):
            def drive():
                dialog = owner.panel_inputs.active_dialog
                try:
                    self.assertIsNotNone(dialog)
                    self.assertEqual(dialog.objectName(), 'importStepReview')
                    self.assertFalse(dialog.isWindow())
                    owner.operation_panel.reposition()
                    self.assertGreaterEqual(owner.operation_panel.y(), 130)
                    self.assertTrue(manager.interaction_locked)
                    listing = dialog.findChild(QtWidgets.QListWidget)
                    self.assertEqual(listing.item(0).text(), source.name)
                    buttons = owner.operation_panel.hosted_buttons[2]
                    self.assertTrue(buttons.button(QtWidgets.QDialogButtonBox.Cancel).isDefault())
                    self.assertIs(manager.parametric_graph, graph)
                    if stale:
                        owner.documents.current = object()
                    QtTest.QTest.mouseClick(buttons.button(choice), QtCore.Qt.LeftButton)
                except BaseException as exc:
                    errors.append(exc)
                    if dialog is not None:
                        dialog.reject()

            timer = QtCore.QTimer(owner.window)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda: owner.panel_inputs.active_dialog and owner.panel_inputs.active_dialog.reject())
            timer.start(2000)
            try:
                with patch.object(QtWidgets.QFileDialog, 'getOpenFileName', return_value=(str(source), 'STEP')):
                    QtCore.QTimer.singleShot(0, owner.window, drive)
                    action.trigger()
            finally:
                timer.stop()
            self.assertEqual(errors, [])
            self.assertIsNone(owner.panel_inputs.active_dialog)

        run(QtWidgets.QDialogButtonBox.Cancel)
        self.assertIs(manager.parametric_graph, graph)
        run(QtWidgets.QDialogButtonBox.Ok, stale=True)
        self.assertIs(manager.parametric_graph, graph)
        owner.report_status.assert_called_once_with('The model changed. Reopen Import STEP.')
        run(QtWidgets.QDialogButtonBox.Ok)
        candidate = manager.parametric_graph
        self.assertEqual([feature.kind for feature in candidate.features], ['primitive', 'frozen_body'])
        self.assertEqual(sorted(round(s.volume) for s in manager.current_part.solids()), [6, 27, 30])
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual([feature.kind for feature in manager.parametric_graph.features], ['primitive'])
        self.assertTrue(manager.redo_solid())
        self.assertEqual(sorted(round(s.volume) for s in manager.current_part.solids()), [6, 27, 30])
        self.assertEqual(source.read_bytes(), original_bytes)
        source.unlink()
        project = Path(directory.name) / 'imported.fcad'
        save_snapshot(project, manager.current_part, [], [], feature_graph=manager.parametric_graph)
        loaded = load_snapshot(project, include_feature_graph=True)[-1]
        self.assertEqual(sorted(round(s.volume) for s in loaded.latest_solid.solids()), [6, 27, 30])
