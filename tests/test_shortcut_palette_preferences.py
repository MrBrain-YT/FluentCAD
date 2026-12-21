"""Command keyboard settings and the S palette share one pin list."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.command_palette import CommandPalette, read_palette_pins, set_palette_pins
from UI.main.preferences import PreferencesDialog, preference_values
from UI.main.shell_language import ShellLanguage
import test_shell_language_controls as preferences_fixture
import test_workspace_ribbon as ribbon_fixture


class ShortcutPalettePreferencesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    close_workspace = ribbon_fixture.WorkspaceRibbonTest.close_workspace

    def owner(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        settings = QtCore.QSettings(str(Path(folder.name) / 'settings.ini'), QtCore.QSettings.IniFormat)
        owner = ribbon_fixture.WorkspaceRibbonTest.workspace(self, 1100, settings)
        owner.preferences = preference_values(settings)
        owner.shortcut_registry = {}
        owner.apply_preferences = Mock()
        callbacks = {'Appearance': 'A', 'Extrude': 'E', 'Unmapped': 'U'}
        for name, key in callbacks.items():
            owner.register_shortcut(name, key, lambda: None)
        owner.tool_tabs.setCurrentWidget(owner.tool_tabs_widgets['solid'])
        owner.shell_language = language = ShellLanguage(owner)
        self.addCleanup(self.app.removeEventFilter, language)
        language.configure('Russian', True)
        return owner

    def dialog(self, owner):
        with patch('UI.main.slicer_preferences.SlicerPreferencesPage', preferences_fixture._PrintingStub):
            dialog = PreferencesDialog(owner)
        self.addCleanup(dialog.close)
        return dialog

    def test_apply_in_shortcut_settings_updates_actual_palette_only_for_this_workspace(self):
        owner = self.owner()
        before_sketch = read_palette_pins(owner.settings, 'sketch')
        before_solid = read_palette_pins(owner.settings, 'solid')
        dialog = self.dialog(owner)
        self.assertTrue(dialog.focus_shortcut('Appearance'))
        self.assertNotIn('Unmapped', dialog.palette_pin_fields)
        checkbox = dialog.palette_pin_fields['Appearance']
        self.assertNotIn('appearance', before_solid)
        self.assertFalse(checkbox.isChecked())
        self.assertIn('палитре S', checkbox.accessibleName())
        dialog.show()
        self.app.processEvents()
        QtTest.QTest.mouseClick(checkbox, QtCore.Qt.LeftButton, pos=QtCore.QPoint(7, checkbox.height() // 2))
        self.assertTrue(checkbox.isChecked())
        dialog.key_fields['Appearance'].setKeySequence(QtGui.QKeySequence('E'))
        self.assertFalse(dialog.apply())
        self.assertEqual(read_palette_pins(owner.settings, 'solid'), before_solid)
        dialog.key_fields['Appearance'].setKeySequence(QtGui.QKeySequence('A'))
        set_palette_pins(owner.settings, 'solid', {'shell': True})
        self.assertTrue(dialog.apply())
        self.assertEqual(read_palette_pins(owner.settings, 'solid'), [*before_solid, 'shell', 'appearance'])
        self.assertEqual(read_palette_pins(owner.settings, 'sketch'), before_sketch)
        workspace, entries = owner._active_command_catalog()
        popup = CommandPalette(owner.window, entries, owner.settings, workspace, lambda *_: '')
        self.addCleanup(popup.close)
        label = entries['appearance'].text().replace('&', '')
        self.assertIn(label, [popup.grid.itemAt(i).widget().accessibleName() for i in range(popup.grid.count())])
        checkbox.setChecked(False)
        dialog.reject()
        self.assertIn('appearance', read_palette_pins(owner.settings, 'solid'))

    def test_deduplicate_old_state_and_keep_unrecognized_commands_without_overwrite(self):
        owner = self.owner()
        owner.settings.setValue('commands/solid/pinned', ['hole', 'hole', 'future-key', ''])
        self.assertEqual(read_palette_pins(owner.settings, 'solid'), ['hole', 'future-key'])
        saved = set_palette_pins(owner.settings, 'solid', {'hole': False, 'appearance': True})
        self.assertEqual(saved, ['future-key', 'appearance'])


if __name__ == '__main__':
    unittest.main()
