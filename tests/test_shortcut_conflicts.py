"""Preferences must validate the actual desktop shortcuts even on the Appearance page."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.preferences import PreferencesDialog
from test_offline_document_recovery import RecoveryTestViewport


class ShortcutConflictsTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.settings = QtCore.QSettings(str(directory / 'prefs.ini'), QtCore.QSettings.IniFormat)
        self.enterContext(patch('UI.main.slicer_preferences.catalog.installation_root', return_value=directory))

    def preferences(self):
        window, central = QtWidgets.QMainWindow(), QtWidgets.QWidget()
        with patch.object(QtCore, 'QSettings', return_value=self.settings), patch(
                'UI.main.content.QtInteractor', RecoveryTestViewport):
            owner = LayoutManager(window, central)
        self.addCleanup(owner.plotter.close)
        self.addCleanup(window.close)
        self.addCleanup(self.app.removeEventFilter, owner.shell_language)
        owner.recovery.timer.stop()
        window.setCentralWidget(central)
        window.resize(980, 660)
        window.show()
        dialog = PreferencesDialog(owner)
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        return dialog

    def apply_russian(self, role):
        dialog = self.preferences()
        self.assertEqual(dialog.tabs.tabText(dialog.tabs.currentIndex()), 'Appearance')
        language = dialog.fields['language']
        language.setCurrentIndex(language.findData('Russian'))
        QtTest.QTest.mouseClick(dialog._dialog_buttons.button(role), QtCore.Qt.LeftButton)
        self.assertEqual(dialog.message.text(), '')
        self.assertEqual(dialog.owner.shell_language.locale, 'Russian')
        self.assertEqual(language.currentText(), 'Русский')
        self.settings.sync()
        saved = QtCore.QSettings(self.settings.fileName(), QtCore.QSettings.IniFormat)
        self.assertEqual(saved.value('preferences/language'), 'Russian')
        for action, key in (('Copy', 'Ctrl+C'), ('Paste', 'Ctrl+V')):
            for name in (f'Sketch: {action} geometry', f'Component: {action}'):
                self.assertEqual(saved.value(f'shortcuts/{name}'), key)
                self.assertEqual(dialog.owner.shortcut_registry[name][0].key(), QtGui.QKeySequence(key))
        return dialog

    def test_apply_russian_with_clean_profile_and_complete_registry(self):
        dialog = self.apply_russian(QtWidgets.QDialogButtonBox.Apply)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog._dialog_buttons.button(QtWidgets.QDialogButtonBox.Apply).text(), 'Применить')

    def test_ok_with_saved_clipboard_defaults_keeps_existing_customizations(self):
        saved = {'appearance/theme': 'dark', 'preferences/icon_size': 28,
                 'shortcuts/Sketch: Copy geometry': 'Ctrl+C', 'shortcuts/Sketch: Paste geometry': 'Ctrl+V',
                 'shortcuts/Fit': 'Ctrl+9', 'shortcuts/Ribbon/solid/box': 'K', 'shortcuts/Hole': ''}
        for name, value in saved.items():
            self.settings.setValue(name, value)
        self.settings.sync()
        dialog = self.apply_russian(QtWidgets.QDialogButtonBox.Ok)
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted)
        for name, value in saved.items():
            self.assertEqual(self.settings.value(name, type=type(value)), value, name)

    def test_rebound_key_dispatches_once_in_each_focus_context_and_checks_all_matches(self):
        dialog = self.preferences()
        owner = dialog.owner
        names = ('Sketch: Copy geometry', 'Component: Copy', 'Find Feature in Timeline')
        for name in names:
            dialog.key_fields[name].setKeySequence(QtGui.QKeySequence('Ctrl+8'))
        box = dialog.key_fields['Ribbon/solid/box']
        box.setKeySequence(QtGui.QKeySequence('Ctrl+8'))
        self.assertFalse(dialog.apply())
        self.assertIn('Sketch: Copy geometry', dialog.message.text())
        self.assertFalse(self.settings.contains('shortcuts/Component: Copy'))
        box.clear()
        dialog.accept()
        self.assertEqual(dialog.result(), QtWidgets.QDialog.Accepted, dialog.message.text())
        spies = []
        for name in names:
            self.assertEqual(self.settings.value(f'shortcuts/{name}'), 'Ctrl+8')
            shortcut = owner.shortcut_registry[name][0]
            shortcut.activated.disconnect()
            spies.append(QtTest.QSignalSpy(shortcut.activated))
        owner.window.activateWindow()
        for index, widget in enumerate((owner.plotter, owner.model_browser, owner.timeline_widget)):
            widget.setFocus()
            self.app.processEvents()
            QtTest.QTest.keyClick(widget, QtCore.Qt.Key_8, QtCore.Qt.ControlModifier)
            self.assertEqual([spy.count() for spy in spies], [int(i <= index) for i in range(len(names))])

    def test_real_conflicts_block_ok_before_any_preference_is_saved(self):
        dialog = self.preferences()
        dialog.fields['icon_size'].setValue(28)
        for name, key, other in (
                ('Component: Paste', 'Ctrl+C', 'Component: Copy'),
                ('Sketch: Copy geometry', 'Ctrl+V', 'Sketch: Paste geometry'),
                ('Undo', 'Ctrl+C', 'Sketch: Copy geometry'),
                ('Component: Copy', 'V', 'Toggle Visibility'),
                ('Component: Copy', 'Ctrl+F', 'Find in Browser…'),
                ('Undo', 'F2', 'Rename Project…'),
                ('Sketch: Copy geometry', 'E', 'Extrude')):
            with self.subTest(name=name, key=key):
                field = dialog.key_fields[name]
                original = field.keySequence()
                field.setKeySequence(QtGui.QKeySequence(key))
                dialog.accept()
                field.setKeySequence(original)
                self.assertTrue(dialog.isVisible())
                self.assertIn(name, dialog.message.text())
                self.assertIn(other, dialog.message.text())
                self.assertFalse(self.settings.contains('preferences/icon_size'))

        dialog.key_fields['Component: Copy'].setKeySequence(QtGui.QKeySequence('Ctrl+9'))
        dialog.key_fields['Toggle Visibility'].setKeySequence(QtGui.QKeySequence('Ctrl+9'))
        self.assertFalse(dialog.apply())
        self.assertIn('Toggle Visibility', dialog.message.text())
        dialog.key_fields['Component: Copy'].setKeySequence(QtGui.QKeySequence('V'))
        self.assertTrue(dialog.apply(), dialog.message.text())
        self.assertEqual(dialog.owner.browser_visibility_shortcut.key(), QtGui.QKeySequence('Ctrl+9'))

    def test_ribbon_scopes_follow_the_active_workspace_after_rebinding(self):
        dialog = self.preferences()
        owner = dialog.owner
        solid, surface = 'Ribbon/solid/box', 'Ribbon/surface/sketch'
        for name in (solid, surface):
            dialog.key_fields[name].setKeySequence(QtGui.QKeySequence('L'))
        self.assertTrue(dialog.apply(), dialog.message.text())
        for workspace, active in (('solid', solid), ('surface', surface)):
            owner.tool_tabs.setCurrentWidget(owner.tool_tabs_widgets[workspace])
            for name in (solid, surface, 'Sketch: Line'):
                self.assertEqual(owner.shortcut_registry[name][0].isEnabled(), name == active)
        dialog.key_fields['Ribbon/solid/revolve'].setKeySequence(QtGui.QKeySequence('L'))
        self.assertFalse(dialog.apply())
        self.assertIn(dialog.shortcut_caption(solid), dialog.message.text())
