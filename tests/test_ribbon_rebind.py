"""Rebind ordinary ribbon actions without changing CAD or stealing typed text."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.preferences import PreferencesDialog, preference_values
import test_shell_language_controls as preferences_fixture
import test_workspace_ribbon as ribbon_fixture


class RibbonRebindTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    close_workspace = ribbon_fixture.WorkspaceRibbonTest.close_workspace

    def owner(self, configured=True):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        settings = QtCore.QSettings(str(Path(folder.name) / 'prefs.ini'), QtCore.QSettings.IniFormat)
        if configured:
            settings.setValue('shortcuts/Ribbon/solid/box', 'K')
        owner = ribbon_fixture.WorkspaceRibbonTest.workspace(self, 1000, settings)
        owner.preferences = preference_values(settings)
        owner.report_status = Mock()
        owner.shortcut_registry = {}
        owner.plotter = QtWidgets.QWidget(owner.window)
        owner.plotter.resize(180, 90)
        owner.plotter.setFocusPolicy(QtCore.Qt.StrongFocus)
        owner.plotter.show()
        owner.window.activateWindow()
        owner.tool_tabs.setCurrentWidget(owner.tool_tabs_widgets['solid'])
        owner.register_shortcut('Extrude', 'E', lambda: None, parent=owner.plotter)
        owner.register_ribbon_command_shortcuts()
        owner.plotter.setFocus()
        self.app.processEvents()
        return owner

    def test_exact_native_key_invokes_only_the_current_canvas_and_never_typed_text(self):
        owner = self.owner()
        _, actions = owner._active_command_catalog()
        box = actions['box']
        key = owner.ribbon_shortcut_binding(box)
        self.assertEqual(key, 'Ribbon/solid/box')
        self.assertEqual(owner.ribbon_shortcut_binding(actions['extrude']), 'Extrude')
        sample = Mock()
        box.triggered.disconnect()
        box.triggered.connect(sample)
        QtTest.QTest.keyClick(owner.plotter, QtCore.Qt.Key_K)
        self.assertEqual(sample.call_count, 1)

        editor = QtWidgets.QLineEdit(owner.plotter)
        editor.show()
        editor.setFocus()
        QtTest.QTest.keyClick(editor, QtCore.Qt.Key_K)
        self.assertEqual(editor.text(), 'k')
        self.assertEqual(sample.call_count, 1)

        owner.tool_tabs.setCurrentWidget(owner.tool_tabs_widgets['surface'])
        owner.plotter.setFocus()
        self.assertFalse(owner.ribbon_shortcuts.bindings[key].shortcut.isEnabled())
        QtTest.QTest.keyClick(owner.plotter, QtCore.Qt.Key_K)
        self.assertEqual(sample.call_count, 1)

        owner.tool_tabs.setCurrentWidget(owner.tool_tabs_widgets['solid'])
        owner.action_manager.interaction_locked = True
        owner.refresh_ribbon_shortcuts(force=True)
        self.assertFalse(owner.ribbon_shortcuts.invoke(key))
        owner.action_manager.interaction_locked = False
        owner.refresh_ribbon_shortcuts(force=True)
        self.assertTrue(owner.ribbon_shortcuts.invoke(key))
        self.assertEqual(sample.call_count, 2)

    def test_keyboard_settings_use_a_readable_caption_and_persist_new_binding(self):
        owner = self.owner(configured=False)
        owner.apply_preferences = lambda _settings, keys: owner.apply_shortcut_preferences(keys)
        _, actions = owner._active_command_catalog()
        key = owner.ribbon_shortcut_binding(actions['box'])
        self.assertNotIn('K', actions['box'].property('shortcutLabel') or '')
        with patch('UI.main.slicer_preferences.SlicerPreferencesPage', preferences_fixture._PrintingStub):
            dialog = PreferencesDialog(owner)
        self.addCleanup(dialog.close)
        self.assertTrue(dialog.focus_shortcut(key))
        self.assertIn('Solid', dialog.key_fields[key].accessibleName())
        self.assertNotIn('Ribbon/', dialog.key_fields[key].accessibleName())
        dialog.key_fields[key].setKeySequence(QtGui.QKeySequence('E'))
        self.assertFalse(dialog.apply())
        self.assertNotIn('Ribbon/', dialog.message.text())
        dialog.key_fields[key].setKeySequence(QtGui.QKeySequence('K'))
        self.assertTrue(dialog.apply())
        self.assertEqual(owner.settings.value('shortcuts/Ribbon/solid/box'), 'K')
        self.assertEqual(actions['box'].property('shortcutLabel'), 'K')
        self.assertTrue(owner.ribbon_shortcuts.bindings[key].shortcut.isEnabled())


if __name__ == '__main__':
    unittest.main()
