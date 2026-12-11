"""Physical Material command, exact Properties, undo ordering and saved graph state."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import pyvista as pv
from PySide6 import QtCore, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.physical_material_dialog import PhysicalMaterialDialog
from UI.model.ActionManager import ActionManager
from UI.model.body_material import edit_body_materials, material_for_body
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


class MaterialValidationTest(unittest.TestCase):
    def test_duplicates_and_bad_density_cannot_attach_to_a_different_body(self):
        value = {'name': 'Stone', 'density_kg_m3': 2400}
        for names in ((), (None,), ('repeated', 'repeated')):
            with self.subTest(names=names):
                with self.assertRaises(ValueError):
                    edit_body_materials({}, names, [0], value)
        for density in (0, -30, float('nan'), float('inf'), True):
            with self.subTest(density=density):
                with self.assertRaises(ValueError):
                    edit_body_materials({}, ('body:a',), [0], {**value, 'density_kg_m3': density})
        self.assertIsNone(material_for_body({'repeated': value}, ('repeated', 'repeated'), 0))


class PhysicalMaterialWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_browser_assignment_undo_redo_and_reopen_use_density_without_geometry_changes(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        first = Feature.create('Bracket', 'primitive', {'type': 'box', 'dimensions': [10, 20, 30]})
        second = Feature.create('Other', 'primitive',
                                {'type': 'box', 'dimensions': [2, 4, 6], 'position': [40, 0, 0]}, first.id)
        graph = FeatureGraph([first, second])
        manager.install_parametric_graph(graph)
        plotter.show(auto_close=False)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.action_manager = manager
        owner.report_status = Mock()
        owner.model_browser = browser = ModelBrowser(owner.window)
        browser.refresh(manager)
        browser.object_command_requested.connect(owner.run_browser_object_command)
        source = manager.current_part
        actor = plotter.actors['main_part']
        body_name = graph.body_names[graph.latest_solid_id][0]
        self.assertIsNotNone(body_name)
        appearances = [{'body': body_name, 'color': '#13579b'}]
        browser.set_body_appearances(appearances)

        def material_exec(dialog):
            dialog.name.setText('<Material & name>')
            dialog.density.setText('NaN')
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            self.assertTrue(dialog.error.text())
            dialog.density.setText('2700,5')
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        def run_menu(text):
            menu = browser._object_menu(browser.object_rows[('body', 0)])
            action = next(item for item in menu.actions() if item.text() == text)
            self.assertTrue(action.isEnabled())
            action.trigger()
            menu.deleteLater()

        def property_text(dialog):
            texts.append(dialog.text())
            self.assertEqual(dialog.textFormat(), QtCore.Qt.PlainText)
            return QtWidgets.QDialog.Accepted

        texts = []
        with patch.object(PhysicalMaterialDialog, 'exec', material_exec):
            run_menu('Physical Material…')
        with patch.object(QtWidgets.QMessageBox, 'exec', property_text):
            run_menu('Body Properties')
            self.assertTrue(owner.show_body_properties(1))
        self.assertIn('Physical Material: <Material & name>', texts[0])
        self.assertIn('Mass: 0.016203 kg', texts[0])
        self.assertIn('Volume: 6000.0000 mm³', texts[0])
        self.assertIn('Mass is unavailable', texts[1])
        self.assertEqual(browser.body_appearance_snapshot(), appearances)
        self.assertIs(manager.current_part, source)
        self.assertIs(plotter.actors['main_part'], actor)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.parametric_graph.body_material(0))
        self.assertIs(manager.current_part, source)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.body_material(0)['density_kg_m3'], 2700.5)
        self.assertIs(plotter.actors['main_part'], actor)
        self.assertEqual(len(manager.parametric_graph.features), 2)

        # A regular modelling candidate need not have been constructed with a
        # cached previous graph. Installation carries metadata by lineage.
        moved = Feature.create('Move selected body', 'move',
                               {'translation': [70, 0, 0], 'body_targets': [body_name]}, second.id)
        manager.install_parametric_graph(FeatureGraph([first, second, moved]))
        def assert_assignment(graph):
            index = graph.body_names[graph.latest_solid_id].index(body_name)
            self.assertEqual(graph.body_material(index)['density_kg_m3'], 2700.5)
            self.assertIsNone(graph.body_material(1 - index))

        assert_assignment(manager.parametric_graph)
        self.assertTrue(manager.undo_solid())  # Undo Move first, not the material.
        assert_assignment(manager.parametric_graph)
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.parametric_graph.body_material(0))
        self.assertTrue(manager.redo_solid())
        self.assertTrue(manager.redo_solid())
        assert_assignment(manager.parametric_graph)
        with tempfile.TemporaryDirectory() as location:
            file = Path(location) / 'material.fcad'
            save_snapshot(file, manager.current_part, [], [], feature_graph=manager.parametric_graph,
                          graph_history={'undo': manager.graph_undo, 'redo': manager.graph_redo})
            _, _, _, loaded, history = load_snapshot(file, include_feature_graph=True, include_graph_history=True)
        assert_assignment(loaded)
        self.assertIn('body_materials', history['undo'][-1])
        self.assertNotIn('body_materials', history['undo'][0])
        manager.install_parametric_graph(loaded, reset_history=True)
        self.assertFalse(manager.graph_undo)
        self.assertEqual(loaded.body_material(0), manager.parametric_graph.body_material(0))

        # Explicit multi-body assignment, then remove only the clicked body.
        with patch.object(PhysicalMaterialDialog, 'exec', material_exec):
            self.assertTrue(owner.open_physical_material({('body', 0), ('body', 1)}))
        self.assertEqual(manager.parametric_graph.body_material(0), manager.parametric_graph.body_material(1))

        def remove_exec(dialog):
            dialog.remove.click()
            return dialog.result()

        with patch.object(PhysicalMaterialDialog, 'exec', remove_exec):
            self.assertTrue(owner.open_physical_material({('body', 1)}))
        self.assertIsNone(manager.parametric_graph.body_material(1))
        self.assertTrue(manager.undo_solid())
        self.assertIsNotNone(manager.parametric_graph.body_material(1))


if __name__ == '__main__':
    unittest.main()
