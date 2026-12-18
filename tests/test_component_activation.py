"""Browser activation and real primitive dialog commit as one owned graph edit."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import pyvista as pv
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import component_projection, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


class ComponentActivationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        self.owner = owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        owner.update_tool_state = Mock()
        owner.tool_tabs = QtWidgets.QTabWidget(owner.window)
        owner.operation_panel = QtWidgets.QWidget(owner.window)
        owner.operation_content = QtWidgets.QWidget(owner.operation_panel)
        layout = QtWidgets.QVBoxLayout(owner.operation_content)
        owner.show_operation_panel = lambda dialog: layout.addWidget(dialog)
        owner.shortcuts = []
        self.manager = manager = owner.action_manager = ActionManager(scene)
        self.browser = browser = owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(browser)
        manager.timeline_callback = lambda: browser.refresh(manager)
        browser.command_requested.connect(owner.run_browser_command)
        self.assembly = Feature.create('Component', 'component_create', new_component_parameters('Sample'))
        self.occurrence = self.assembly.parameters['occurrence_id']
        self.definition = self.assembly.parameters['definition_id']
        self.initial = self.graph_with_root_stock()
        manager.install_parametric_graph(self.initial, reset_history=True)
        self.addCleanup(QtCore.QCoreApplication.sendPostedEvents, None, QtCore.QEvent.DeferredDelete)

    def graph_with_root_stock(self):
        stock = Feature.create('Root stock', 'primitive', {'type': 'box', 'dimensions': [2, 3, 4]})
        return FeatureGraph([stock, self.assembly])

    def choose(self, row, text):
        menu = self.browser._component_placement_menu(row)
        action = next(action for action in menu.actions() if action.text() == text)
        self.assertTrue(action.isEnabled())
        action.trigger()
        menu.deleteLater()

    def primitive(self, accept, x):
        owner = self.owner
        self.assertTrue(owner.open_primitive_command('box'))
        dialog = owner.active_operation_dialog
        self.assertTrue(self.manager.interaction_locked)
        self.assertEqual([dialog.operation.itemData(i) for i in range(dialog.operation.count())], ['new_body'])
        dialog.position[0].setValue(x)
        dialog.flush_preview()
        dialog.show()
        self.app.processEvents()
        button = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok if accept else QtWidgets.QDialogButtonBox.Cancel)
        self.assertTrue(button.isEnabled(), dialog.message.text())
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            QtTest.QTest.mouseClick(button, QtCore.Qt.LeftButton)
            warning.assert_not_called()
        self.assertFalse(self.manager.interaction_locked)
        self.assertIsNone(owner.active_operation_dialog)
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)

    def test_browser_activation_cancel_owned_primitive_single_undo_root_and_save(self):
        manager, browser = self.manager, self.browser
        key = ('component', self.occurrence)
        self.choose(browser.object_rows[key], 'Activate Component')
        self.assertEqual(manager.active_component_occurrence, self.occurrence)
        self.assertIn('Active', browser.object_rows[key].text(0))
        self.assertIs(manager.parametric_graph, self.initial)
        self.primitive(False, 35)
        self.assertFalse(manager.graph_undo)
        self.primitive(True, 35)
        self.assertEqual(len(manager.graph_undo), 1)
        graph = manager.parametric_graph
        primitive, assignment = graph.features[-2:]
        self.assertEqual((primitive.kind, assignment.kind), ('primitive', 'component_assign'))
        owned_name = f'body:{primitive.id}'
        self.assertEqual(component_projection(graph)[1], {owned_name: self.definition})
        self.assertEqual(graph.body_names[graph.latest_solid_id][0], self.initial.body_names[self.initial.latest_solid_id][0])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.active_component_occurrence, self.occurrence)
        self.assertEqual(len(manager.current_part.solids()), 1)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(component_projection(manager.parametric_graph)[1], {owned_name: self.definition})
        self.choose(browser.document, 'Activate Root')
        self.assertIsNone(manager.active_component_occurrence)
        self.assertNotIn('Active', browser.object_rows[key].text(0))
        self.primitive(True, -35)
        graph = manager.parametric_graph
        self.assertEqual(len(graph.latest_solid.solids()), 3)
        self.assertEqual(graph.features[-1].kind, 'primitive')
        self.assertEqual(component_projection(graph)[1], {owned_name: self.definition})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'owned.fcad'
            save_snapshot(path, manager.current_part, [], [], feature_graph=graph)
            _, _, _, loaded = load_snapshot(path, include_feature_graph=True)
            self.assertEqual(component_projection(loaded)[1], {owned_name: self.definition})
            self.assertEqual(len(loaded.latest_solid.solids()), 3)

    def test_empty_component_creates_first_solid_and_undoing_creation_clears_context(self):
        manager, browser = self.manager, self.browser
        manager.install_parametric_graph(FeatureGraph(), reset_history=True, allow_empty=True)
        manager.install_parametric_graph(FeatureGraph([self.assembly]), allow_empty=True)
        self.choose(browser.object_rows[('component', self.occurrence)], 'Activate Component')
        self.primitive(True, 17)
        self.assertEqual(len(manager.current_part.solids()), 1)
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.current_part)
        self.assertEqual(manager.active_component_occurrence, self.occurrence)
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.active_component_occurrence)
        self.assertNotIn(('component', self.occurrence), browser.object_rows)

    def test_other_modeling_paths_and_stale_primitive_fail_closed(self):
        manager, owner, browser = self.manager, self.owner, self.browser
        self.choose(browser.object_rows[('component', self.occurrence)], 'Activate Component')
        action = QtGui.QAction()
        action.setProperty('requiresRootContext', True)
        callback = Mock()
        owner.run_ribbon_command(action, callback, False)
        callback.assert_not_called()
        self.assertIn('Activate Root', owner.command_unavailable('extrude', action))
        with self.assertRaisesRegex(ValueError, 'Activate Root'):
            manager.install_parametric_graph(self.initial.inserting(len(self.initial.features), [
                Feature.create('Plane', 'datum_plane', {'origin': [0, 0, 5]})]))
        manager.activate_sketch_mode()
        self.assertFalse(manager.selecting_sketch_plane)
        self.assertTrue(owner.activate_component_context(None))
        with self.assertRaisesRegex(ValueError, 'modeling context changed'):
            manager.commit_component_primitive(self.initial, self.occurrence, 'box', [10] * 3, [0] * 3)
        self.assertIs(manager.parametric_graph, self.initial)
        self.assertFalse(manager.graph_undo)

    def test_native_primitive_formula_preview_cancel_then_owned_commit(self):
        manager = self.manager
        manager.document_units = 'in'
        self.choose(self.browser.object_rows[('component', self.occurrence)], 'Activate Component')

        def open_draft():
            self.assertTrue(self.owner.open_primitive_command('box'))
            dialog = self.owner.active_operation_dialog
            dialog.position[0].setValue(80)
            dialog.show()
            self.app.processEvents()
            width, depth = dialog.inline_fields[:2]
            QtTest.QTest.mouseClick(width.toggle, QtCore.Qt.LeftButton)
            QtTest.QTest.keyClicks(width.expression, 'plate_width = 1 in')
            QtTest.QTest.mouseClick(depth.toggle, QtCore.Qt.LeftButton)
            QtTest.QTest.keyClicks(depth.expression, 'plate_width / 2')
            dialog.flush_preview()
            self.assertIsNotNone(dialog.result_shape, dialog.message.text())
            self.assertAlmostEqual(dialog.result_shape.volume - self.initial.latest_solid.volume, 25.4 * 12.7 * 10)
            self.assertIs(manager.parametric_graph, self.initial)
            self.assertNotIn('plate_width', manager.parametric_graph.parameters)
            self.assertFalse(manager.graph_undo)
            return dialog

        dialog = open_draft()
        QtTest.QTest.mouseClick(dialog.buttons.button(QtWidgets.QDialogButtonBox.Cancel), QtCore.Qt.LeftButton)
        self.assertIs(manager.parametric_graph, self.initial)
        self.assertNotIn('extrude_preview', manager.plotter.actors)
        self.assertFalse(manager.graph_undo)

        dialog = open_draft()
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            QtTest.QTest.mouseClick(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok), QtCore.Qt.LeftButton)
            warning.assert_not_called()
        committed = manager.parametric_graph
        self.assertIsNot(committed, self.initial)
        primitive, assignment = committed.features[-2:]
        self.assertEqual(primitive.parameters['dimensions'], ['plate_width', 'plate_width / 2', 10.])
        self.assertEqual(committed.parameters['plate_width'], '1 in')
        self.assertEqual(committed.parameters.annotations['plate_width'], {'favorite': True})
        self.assertEqual(assignment.kind, 'component_assign')
        owned = f'body:{primitive.id}'
        self.assertEqual(component_projection(committed)[1], {owned: self.definition})
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn('plate_width', manager.parametric_graph.parameters)
        self.assertEqual(len(manager.current_part.solids()), 1)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), committed.to_data())

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'inline-primitive.fcad'
            save_snapshot(path, manager.current_part, [], [], feature_graph=manager.parametric_graph,
                          units=manager.document_units)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), committed.to_data())
        reopened.set_parameters({'plate_width': '20 mm'})
        self.assertAlmostEqual(reopened.latest_solid.volume - self.initial.latest_solid.volume, 2000)
        self.assertEqual(component_projection(reopened)[1], {owned: self.definition})

    def test_cylinder_diameter_mode_keeps_physical_size_and_preserves_authored_formula(self):
        manager = self.manager
        manager.document_units = 'in'
        self.assertTrue(self.owner.open_primitive_command('cylinder'))
        dialog = self.owner.active_operation_dialog
        dialog.position[0].setValue(80.)
        original_radius = dialog.dimensions[0].value()
        dialog.diameter_mode.setChecked(True)
        self.assertAlmostEqual(dialog.dimensions[0].value(), 2. * original_radius)
        self.assertEqual(dialog.primitive_parameters()[0][0], original_radius)
        self.assertEqual(dialog.dimensions[0].property('geometryValueFactor'), .5)
        dialog.diameter_mode.setChecked(False)
        self.assertAlmostEqual(dialog.dimensions[0].value(), original_radius)
        dialog.diameter_mode.setChecked(True)
        radial = dialog.inline_fields[0]
        radial.toggle.setChecked(True)
        self.assertFalse(dialog.diameter_mode.isEnabled())
        radial.expression.setText('tool_diameter = 1 in')
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertIs(manager.parametric_graph, self.initial)
        self.assertAlmostEqual(dialog._inline_plan.values[0], 12.7)
        self.assertEqual(dialog._inline_plan.arguments[0], '(tool_diameter) / 2')
        QtTest.QTest.mouseClick(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok), QtCore.Qt.LeftButton)
        committed = manager.parametric_graph
        primitive = committed.features[-1]
        self.assertEqual(primitive.parameters['dimensions'][0], '(tool_diameter) / 2')
        self.assertEqual(committed.parameters['tool_diameter'], '1 in')
        self.assertEqual(len(manager.graph_undo), 1)

    def test_native_primitive_formula_links_existing_model_dimension(self):
        from UI.model.model_dimension_links import BINDINGS, add_aliases

        manager = self.manager
        source = next(step for step in self.initial.features if step.kind == 'primitive')
        features = add_aliases(self.initial.features, self.initial.parameters,
                               {(source.id, 'dimensions:0')})
        graph = FeatureGraph(features, self.initial.parameters, previous=self.initial)
        manager.install_parametric_graph(graph, record=False)
        self.assertTrue(self.owner.activate_component_context(self.occurrence))
        self.assertTrue(self.owner.open_primitive_command('box'))
        dialog = self.owner.active_operation_dialog
        dialog.position[0].setValue(80)
        width = dialog.inline_fields[0]
        width.toggle.setChecked(True)
        width.expression.setText('d0 / 2')
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        expected = graph.model_dimensions_for()['d0'].value / 2 * 100.
        self.assertAlmostEqual(dialog.result_shape.volume - graph.latest_solid.volume, expected)
        self.assertIs(manager.parametric_graph, graph)
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            QtTest.QTest.mouseClick(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok), QtCore.Qt.LeftButton)
            warning.assert_not_called()
        candidate = manager.parametric_graph
        primitive, assignment = candidate.features[-2:]
        self.assertEqual(primitive.parameters[BINDINGS]['d0'][0], source.id)
        self.assertEqual(assignment.kind, 'component_assign')
        self.assertAlmostEqual(candidate.latest_solid.volume - graph.latest_solid.volume, expected)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_invalid_inline_formula_clears_preview_and_refuses_stale_model(self):
        self.assertTrue(self.owner.open_primitive_command('box'))
        dialog = self.owner.active_operation_dialog
        width, depth = dialog.inline_fields[:2]
        width.toggle.setChecked(True)
        width.expression.setText('dimension = 3 mm')
        depth.toggle.setChecked(True)
        depth.expression.setText('dimension = 4 mm')
        dialog.flush_preview()
        self.assertIn('already in use', dialog.message.text())
        self.assertIsNone(dialog.result_shape)
        self.assertNotIn('extrude_preview', self.manager.plotter.actors)
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        depth.expression.setText('dimension')
        dialog.flush_preview()
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        # Simulate a changed active context before committing the prepared input.
        self.manager.active_component_occurrence = self.occurrence
        dialog.accept()
        self.assertIn('modeling context changed', dialog.message.text())
        self.assertIsNone(dialog.primitive_candidate)
        self.assertIs(self.manager.parametric_graph, self.initial)
        self.assertFalse(self.manager.graph_undo)
        dialog.reject()
