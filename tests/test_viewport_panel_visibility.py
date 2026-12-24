"""Remember workspace panel visibility independently of the active CAD model."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.viewport_panel_visibility import ViewportPanelDialog, ViewportPanels
from UI.model.feature_graph import Feature, FeatureGraph


class ViewportPanelVisibilityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'layout.ini'

    def test_missing_preferences_default_visible_and_only_explicit_false_is_loaded(self):
        settings = QtCore.QSettings(str(self.path), QtCore.QSettings.IniFormat)
        self.assertEqual(ViewportPanels.load(settings), ViewportPanels())
        settings.setValue('layout/show_cube', False)
        settings.setValue('layout/show_browser', False)
        settings.setValue('layout/browser_width', 325)
        settings.sync()
        reopened = QtCore.QSettings(str(self.path), QtCore.QSettings.IniFormat)
        self.assertEqual(ViewportPanels.load(reopened), ViewportPanels(False, True, False))
        self.assertEqual(reopened.value('layout/browser_width', type=int), 325)

    def workspace(self):
        if os.getenv('FLUENTCAD_NATIVE_DRAG_TEST') != 'isolated':
            self.skipTest('Hosted native viewport needs a dedicated test display.')
        from UI.main.content import LayoutManager

        self.assertEqual(self.app.platformName(), 'xcb')
        settings = QtCore.QSettings(str(self.path), QtCore.QSettings.IniFormat)
        window, pane = QtWidgets.QMainWindow(), QtWidgets.QWidget()
        with patch('PySide6.QtCore.QSettings', return_value=settings):
            owner = LayoutManager(window, pane)
        window.setCentralWidget(pane)
        window.resize(1100, 770)
        window.show()
        window.activateWindow()
        self.app.processEvents()

        def close():
            owner.recovery.timer.stop()
            window.removeEventFilter(owner.recovery)
            self.app.processEvents()
            owner.plotter.close()
            window.close()

        self.addCleanup(close)
        return owner

    def send_shortcut(self, owner, key):
        owner.plotter.setFocus()
        self.app.processEvents()
        QtTest.QTest.keyClick(owner.plotter, key, QtCore.Qt.ControlModifier | QtCore.Qt.AltModifier)
        self.app.processEvents()

    def test_real_keys_preserve_visibility_after_reopen_and_reset_without_history(self):
        owner = self.workspace()
        manager = owner.action_manager
        stock = Feature.create('Stock in active tab', 'primitive', {'type': 'box', 'dimensions': [3., 6., 9.]})
        graph = FeatureGraph([stock])
        manager.install_parametric_graph(graph, reset_history=True)
        selection = manager.project_selection.keys()
        camera = tuple(tuple(point) for point in owner.plotter.camera_position)
        self.assertEqual(owner.viewport_panels.state(), ViewportPanels())
        self.send_shortcut(owner, QtCore.Qt.Key_V)
        self.assertEqual(owner.viewport_panels.state(), ViewportPanels(False, True, True))
        self.send_shortcut(owner, QtCore.Qt.Key_N)
        self.assertEqual(owner.viewport_panels.state(), ViewportPanels(False, False, True))
        self.send_shortcut(owner, QtCore.Qt.Key_B)
        hidden = ViewportPanels(False, False, False)
        self.assertEqual(owner.viewport_panels.state(), hidden)
        self.assertFalse(owner.browser_toggle.isChecked())
        self.assertIs(manager.parametric_graph, graph)
        self.assertEqual(manager.project_selection.keys(), selection)
        self.assertEqual(tuple(tuple(point) for point in owner.plotter.camera_position), camera)
        self.assertFalse(manager.graph_undo)
        owner.settings.sync()

        fresh = self.workspace()
        self.assertEqual(fresh.viewport_panels.state(), hidden)
        self.assertFalse(fresh.browser_toggle.isChecked())
        self.assertFalse(fresh.navigation_cube.isVisible())
        self.assertFalse(fresh.navigation.isVisible())
        self.assertFalse(fresh.browser_panel.isVisible())
        fresh.reset_workspace_layout()
        self.assertEqual(fresh.viewport_panels.state(), ViewportPanels())
        self.assertTrue(fresh.browser_toggle.isChecked())
        fresh.settings.sync()
        self.assertEqual(ViewportPanels.load(fresh.settings), ViewportPanels())
        self.assertTrue(all(fresh.settings.value(f'layout/show_{key}', False, type=bool)
                            for key in ('cube', 'navigation', 'browser')))

    def test_utilities_can_restore_all_hidden_panels_and_cancel_preserves_preferences(self):
        owner = self.workspace()
        owner.shell_language.locale = 'Russian'
        owner.settings.setValue('layout/browser_width', 325)
        owner.browser_panel.user_width = 325
        baseline = ViewportPanels(False, False, False)
        owner.viewport_panels.apply(baseline)
        errors = []
        manager = owner.action_manager
        graph = manager.parametric_graph

        def drive(apply):
            panel = owner.panel_inputs.active_dialog
            try:
                self.assertIsInstance(panel, ViewportPanelDialog)
                self.assertEqual(panel.windowTitle(), 'Панели области просмотра…')
                self.assertEqual(panel.state(), baseline)
                self.assertEqual(owner.viewport_panels.state(), baseline)
                self.assertFalse(panel.isWindow())
                QtTest.QTest.mouseClick(panel.defaults, QtCore.Qt.LeftButton)
                self.assertEqual(panel.state(), ViewportPanels())
                self.assertEqual(owner.viewport_panels.state(), baseline)
                self.assertEqual(ViewportPanels.load(owner.settings), baseline)
                key = QtWidgets.QDialogButtonBox.Apply if apply else QtWidgets.QDialogButtonBox.Cancel
                owner.operation_panel.hosted_buttons[2].button(key).click()
            except BaseException as exc:
                errors.append(exc)
                panel.reject()

        action = owner.command_actions['viewport_panels']
        for apply in (False, True):
            QtCore.QTimer.singleShot(100, lambda: drive(apply))
            action.trigger()
            if errors:
                raise errors[0]
            self.assertEqual(owner.viewport_panels.state(), ViewportPanels() if apply else baseline)
            self.assertEqual(ViewportPanels.load(owner.settings), ViewportPanels() if apply else baseline)
            self.assertIs(manager.parametric_graph, graph)
            self.assertFalse(manager.graph_undo)
            self.assertEqual(owner.browser_panel.user_width, 325)
            self.assertEqual(owner.settings.value('layout/browser_width', type=int), 325)
