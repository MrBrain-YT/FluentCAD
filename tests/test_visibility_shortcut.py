"""Fusion-style V shortcut in the canvas and the project tree."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtTest, QtWidgets
import pyvista as pv
from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


class VisibilityShortcutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name).resolve()
        owner = self.owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        center = QtWidgets.QWidget()
        owner.window.setCentralWidget(center)
        layout = QtWidgets.QVBoxLayout(center)
        owner.plotter = QtWidgets.QWidget()
        owner.plotter.setFocusPolicy(QtCore.Qt.StrongFocus)
        self.search = QtWidgets.QLineEdit()
        owner.model_browser = ModelBrowser()
        for widget in (self.search, owner.model_browser, owner.plotter):
            layout.addWidget(widget)
        owner.settings = QtCore.QSettings(str(self.directory / 'test.ini'), QtCore.QSettings.IniFormat)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.documents = Mock()
        owner.shortcuts, owner.shortcut_registry = [], {}
        owner.register_visibility_shortcut()

        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        owner.action_manager = manager = ActionManager(scene)
        manager.timeline_callback = lambda: owner.model_browser.refresh(manager)
        first = Feature.create('Bracket', 'primitive', {'type': 'box', 'dimensions': [2, 3, 4]})
        datum = Feature.create('Section', 'datum_plane', {'origin': [0, 0, 9]})
        self.body, self.plane = ('body', 0), ('datum', datum.id)
        manager.install_parametric_graph(FeatureGraph([first, datum]))
        owner.window.resize(550, 470)
        owner.window.show()
        owner.window.activateWindow()
        self.app.processEvents()

    def press_v(self, widget):
        widget.setFocus()
        self.app.processEvents()
        QtTest.QTest.keyClick(widget, QtCore.Qt.Key_V)

    def shown(self, key):
        return self.owner.model_browser.object_rows[key].checkState(0) == QtCore.Qt.Checked

    def test_canvas_hide_and_tree_repeat_show(self):
        owner = self.owner
        manager = owner.action_manager
        manager.selected_face_ids = {0}
        self.press_v(owner.plotter)
        self.assertFalse(self.shown(self.body))
        self.assertFalse(manager.plotter.actors['main_part'].GetVisibility())
        self.assertEqual(manager.selected_face_ids, set())
        owner.documents.refresh.assert_called_once_with()

        browser = owner.model_browser
        browser.setCurrentItem(browser.object_rows[self.body])
        self.press_v(browser)
        self.assertTrue(self.shown(self.body))
        self.assertTrue(manager.plotter.actors['main_part'].GetVisibility())
        self.assertEqual(browser.selected_object_keys(), [self.body])
        self.press_v(browser)
        self.assertFalse(self.shown(self.body))

    def test_mixed_selection_and_save_reopen(self):
        owner = self.owner
        manager = owner.action_manager
        browser = owner.model_browser
        self.assertTrue(self.shown(self.body))
        self.assertFalse(self.shown(self.plane))
        browser.object_rows[self.body].setSelected(True)
        browser.object_rows[self.plane].setSelected(True)
        self.press_v(browser)
        self.assertFalse(self.shown(self.body))
        self.assertTrue(self.shown(self.plane))
        self.assertEqual(set(browser.selected_object_keys()), {self.body, self.plane})

        path = self.directory / 'visibility.fcad'
        save_snapshot(path, manager.current_part, [], [], feature_graph=manager.parametric_graph,
                      visibility=browser.export_visibility())
        _, _, _, graph, saved = load_snapshot(path, include_feature_graph=True, include_visibility=True)
        manager.install_parametric_graph(graph, reset_history=True)
        browser.restore_visibility(manager, saved)
        self.assertFalse(self.shown(self.body))
        self.assertTrue(self.shown(self.plane))

    def test_batch_masks_multiple_hidden_bodies_once(self):
        owner = self.owner
        manager = owner.action_manager
        browser = owner.model_browser
        first = manager.parametric_graph.features[0]
        second = Feature.create('Cylinder', 'primitive', {
            'type': 'cylinder', 'dimensions': [1, 5], 'position': [6, 0, 0],
        }, first.id)
        manager.install_parametric_graph(FeatureGraph([first, second]))
        keys = [key for key in browser.object_rows if key[0] == 'body']
        self.assertEqual(len(keys), 2)
        for key in keys:
            browser.object_rows[key].setSelected(True)
        with patch.object(browser, '_apply_body_visibility', wraps=browser._apply_body_visibility) as mask:
            self.press_v(browser)
            mask.assert_called_once_with()
        self.assertFalse(any(self.shown(key) for key in keys))

    def test_text_focus_no_selection_and_locked_operations_are_noops(self):
        owner = self.owner
        browser = owner.model_browser
        self.press_v(owner.plotter)
        self.assertTrue(self.shown(self.body))
        browser.object_rows[self.body].setSelected(True)
        self.press_v(self.search)
        self.assertEqual(self.search.text(), 'v')
        self.assertTrue(self.shown(self.body))
        owner.action_manager.interaction_locked = True
        self.press_v(browser)
        self.assertTrue(self.shown(self.body))
        owner.documents.refresh.assert_not_called()


if __name__ == '__main__':
    unittest.main()
