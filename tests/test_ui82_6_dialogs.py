"""Preferences and Export in small windows, with local-only test settings."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtGui, QtTest, QtWidgets as W

from UI.main.export_dialog import ExportDialog, ExportPage
from UI.main.preferences import PreferencesDialog, preference_values
from UI.main.shell_language import ShellLanguage
from UI.main.theme import bootstrap_windows_ui_font


class SettingsDialogsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = W.QApplication.instance() or W.QApplication([])
        bootstrap_windows_ui_font()

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch('UI.main.slicer_preferences.catalog.installation_root', return_value=self.root))
        window = W.QMainWindow()
        self.addCleanup(self.app.sendPostedEvents, window, QtCore.QEvent.DeferredDelete)
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        settings = QtCore.QSettings(str(self.root / 'settings.ini'), QtCore.QSettings.IniFormat)
        self.owner = SimpleNamespace(
            window=window, settings=settings, preferences=preference_values(settings), apply_preferences=Mock(),
            documents=SimpleNamespace(current=SimpleNamespace(path=self.root / 'part.2.fcad')),
            shortcut_registry={name: (QtGui.QShortcut(QtGui.QKeySequence(key), window), key)
                               for name, key in [('Extrude', 'E'), ('Hole', 'H'), ('Repeat Last Command', 'Space')]})
        self.owner.shell_language = ShellLanguage(self.owner)
        self.addCleanup(self.app.removeEventFilter, self.owner.shell_language)
        self.owner.shell_language.locale = 'Russian'

    def show(self, dialog):
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        return dialog

    def export(self):
        dialog = ExportDialog(self.owner, 'step', formats={'step': ('STEP model', '.step', '.stp'),
                                                           'pdf': ('Drawing PDF', '.pdf')}, stem='Plate.2')
        self.addCleanup(dialog.dispose)
        return self.show(dialog)

    def test_sidebar_switches_to_compact_navigation_without_losing_edits(self):
        dialog = self.show(PreferencesDialog(self.owner, 'graphics'))
        dialog.resize(940, 540)
        self.app.processEvents()
        self.assertTrue(dialog.navigation.isVisible())
        self.assertEqual(dialog.navigation.currentItem().text(), 'Графика')
        dialog.navigation.setCurrentRow(3)
        dialog.fields['grid_step'].setValue(2.5)
        dialog.resize(575, 375)
        self.app.processEvents()
        self.assertTrue(dialog._category.isVisible())
        self.assertEqual(dialog._category.currentText(), 'Моделирование')
        scroll = dialog.tabs.currentWidget().findChild(W.QScrollArea)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        self.assertTrue(dialog._dialog_buttons.isVisible())
        dialog._category.setCurrentIndex(0)
        self.assertEqual(dialog.tabs.currentIndex(), 0)
        self.assertEqual(dialog.fields['theme'].currentText(), 'Системная')
        dialog._reset.click()
        self.assertEqual(dialog.fields['grid_step'].value(), 2.5)
        self.assertFalse(self.owner.settings.allKeys())

    def test_shortcut_lookup_conflict_and_repeat_label_use_the_proposed_keys(self):
        dialog = self.show(PreferencesDialog(self.owner, 'Shortcuts'))
        search, table = dialog._shortcut_search, dialog._shortcut_table
        dialog.key_fields['Repeat Last Command'].setKeySequence(QtGui.QKeySequence('Ctrl+8'))
        self.assertIn('Ctrl+8', dialog.fields['space_repeats_command'].accessibleName())
        search.setText('ctrl+8')
        self.assertEqual([i for i in range(3) if not table.isRowHidden(i)], [2])
        QtTest.QTest.keyClick(search, QtCore.Qt.Key_Return)
        self.assertTrue(dialog.key_fields['Repeat Last Command'].hasFocus())
        self.assertTrue(dialog.isVisible())
        self.owner.apply_preferences.assert_not_called()
        repeat = dialog.key_fields['Repeat Last Command']
        QtTest.QTest.keyClick(repeat, QtCore.Qt.Key_F8)
        repeat.clear()
        self.assertEqual(repeat.findChild(W.QLineEdit).placeholderText(), 'Нажмите клавиши')
        self.assertIn('Не назначено', dialog.fields['space_repeats_command'].accessibleName())
        search.setText('no-such-command')
        self.assertTrue(dialog._shortcut_empty.isVisible())
        dialog.tabs.setCurrentIndex(0)
        dialog.key_fields['Hole'].setKeySequence(QtGui.QKeySequence('E'))
        self.assertFalse(dialog.apply())
        self.owner.apply_preferences.assert_not_called()
        self.assertEqual(dialog.tabs.currentIndex(), dialog._shortcuts_tab)
        self.assertEqual([i for i in range(3) if not table.isRowHidden(i)], [0, 1])
        self.assertIn('Выдавливание', dialog.message.text())
        self.assertIn('Отверстие', dialog.message.text())
        self.assertTrue(dialog.key_fields['Hole'].property('invalid'))
        dialog.key_fields['Hole'].setKeySequence(QtGui.QKeySequence('H'))
        self.assertTrue(dialog.apply())
        self.assertTrue(dialog.message.isHidden())
        self.assertFalse(dialog.key_fields['Hole'].property('invalid'))

    def test_bad_recovery_folder_focuses_files_before_any_write(self):
        dialog = self.show(PreferencesDialog(self.owner))
        folder = dialog.fields['recovery_folder']
        file = self.root / 'file'
        file.touch()
        for path in ('relative', file, file / 'folder'):
            folder.setText(str(path))
            self.assertFalse(dialog.apply())
            self.assertEqual(dialog.tabs.tabText(dialog.tabs.currentIndex()), 'Файлы')
            self.assertTrue(folder.hasFocus())
            self.assertIn('папк', dialog.message.text().lower())
        self.assertFalse(self.owner.settings.allKeys())
        self.owner.apply_preferences.assert_not_called()
        folder.setText(str(self.root / 'future'))
        self.assertTrue(dialog.apply())
        self.assertFalse((self.root / 'future').exists())

    def test_scaled_font_and_live_language_preserve_pending_values(self):
        font = self.owner.window.font()
        font.setPointSize(18)
        self.owner.window.setFont(font)
        dialog = self.show(PreferencesDialog(self.owner))
        self.assertGreaterEqual(dialog.fields['language'].fontMetrics().height(), 20)
        self.assertLessEqual(dialog.width(), dialog.screen().availableGeometry().width())
        dialog.fields['theme'].setCurrentIndex(2)
        self.owner.shell_language.locale = 'English'
        self.owner.shell_language.changed.emit()
        self.assertEqual(dialog.fields['theme'].currentText(), 'Dark')
        self.assertEqual(dialog.fields['theme'].currentData(), 'dark')
        self.assertEqual(dialog._browse.text(), 'Browse…')
        self.assertEqual(dialog._reset.text(), 'Reset this page')
        self.assertEqual(dialog.slicer_page.transfer_policy.currentText(), 'Ask each time')
        self.assertEqual(dialog.slicer_page.check.text(), 'Find official versions')
        self.assertIn('Slicer installation', [w.text() for w in dialog.slicer_page.findChildren(W.QLabel)])
        dialog._category.setCurrentIndex(1)
        dialog.fields['mouse_setup'].setCurrentIndex(1)
        self.assertFalse(dialog.fields['middle_orbits'].isEnabled())
        self.assertIn('Custom', dialog.fields['middle_orbits'].toolTip())
        dialog._reset.click()
        self.assertEqual(dialog.fields['middle_orbits'].toolTip(), '')

    def test_export_name_validation_never_truncates_or_suggests_a_second_extension(self):
        dialog = self.export()
        self.assertEqual(dialog.destination, self.root / 'Plate.2.step')
        self.assertEqual(dialog.extension.text(), '.step')
        for invalid in ('plate.pdf', 'a' * 250 + '.step.bad', '😀' * 126):
            dialog.name.setText(invalid)
            self.assertEqual(dialog.name.text(), invalid)
            self.assertIsNone(dialog.destination)
            self.assertTrue(dialog.extension.isHidden())
            self.assertFalse(dialog.export.isEnabled())
            self.assertTrue(dialog.name.property('invalid'))
        dialog.name.setText('Plate.3.StP')
        self.assertTrue(dialog.extension.isHidden())
        self.assertEqual(dialog.destination, self.root / 'Plate.3.StP')
        dialog.format.setCurrentIndex(1)
        self.assertEqual(dialog.destination, self.root / 'Plate.3.pdf')
        self.assertEqual(dialog.extension.text(), '.pdf')
        self.assertFalse(dialog.name.property('invalid'))

    def test_export_folder_and_existing_directory_target_feedback_clear_on_correction(self):
        dialog = self.export()
        dialog.folder.setText(str(self.root / 'missing'))
        self.assertEqual(dialog.extension.text(), '.step')
        self.assertIn('папк', dialog.folder.accessibleDescription())
        self.assertFalse(dialog.export.isEnabled())
        (self.root / 'Plate.2.step').mkdir()
        dialog.folder.setText(str(self.root))
        self.assertEqual(dialog.folder.accessibleDescription(), '')
        self.assertTrue(dialog.name.property('invalid'))
        self.assertIn('Папка', dialog.message.text())
        dialog.name.setText('other')
        self.assertTrue(dialog.export.isEnabled())
        self.assertFalse(dialog.message.isVisible())
        QtTest.QTest.keyClick(dialog.name, QtCore.Qt.Key_Escape)
        self.assertEqual(dialog.result(), W.QDialog.Rejected)
        self.assertFalse((self.root / 'other.step').exists())

    def test_switching_format_resizes_options_and_resets_the_scroll_position(self):
        def page(_owner, key, _context):
            panel = W.QWidget()
            label = W.QLabel('Option')
            label.setMinimumHeight(900 if key == 'stl' else 150)
            W.QVBoxLayout(panel).addWidget(label)
            return ExportPage(panel, Mock())

        with patch('UI.main.export_dialog._make_page', side_effect=page):
            dialog = ExportDialog(self.owner, 'stl')
            self.addCleanup(dialog.dispose)
            self.show(dialog)
            bar = dialog.scroll.verticalScrollBar()
            self.assertGreater(bar.maximum(), 0)
            bar.setValue(bar.maximum())
            dialog.format.setCurrentIndex(dialog.format.findData('step'))
            self.app.processEvents()
            self.assertEqual(bar.value(), 0)
            self.assertEqual(bar.maximum(), 0)
            self.assertTrue(dialog.export.isVisible())
