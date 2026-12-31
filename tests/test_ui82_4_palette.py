"""Keyboard, bilingual lookup and sizing of the on-canvas S palette."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.command_palette import CommandPalette, read_palette_pins
from UI.main.shell_language import ShellLanguage


class PaletteTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.settings = QtCore.QSettings(str(Path(directory.name) / 'palette.ini'), QtCore.QSettings.IniFormat)
        self.window = QtWidgets.QMainWindow()
        self.window.show()
        self.addCleanup(self.window.close)
        self.language = ShellLanguage(SimpleNamespace(window=self.window))
        self.addCleanup(self.app.removeEventFilter, self.language)
        self.entries = {key: QtGui.QAction(name, self.window) for key, name in (
            ('fillet_selected', 'Fillet'), ('inspect_edges', 'Measure selected edges'),
            ('angle', 'Plane at Angle'), ('center', 'Center of Mass'), ('comb_analysis', 'Curvature Comb Analysis'),
            ('circle', 'Center circle'), ('circle_distance', 'Circle / Arc Center Distance'))}
        self.settings.setValue('commands/solid/pinned', ['fillet_selected', 'angle', 'circle_distance'])
        self.entries['angle'].setProperty('shortcutLabel', 'Ctrl+Shift+K')

    def popup(self, reason=lambda *_: ''):
        popup = CommandPalette(self.window, self.entries, self.settings, 'solid', reason,
                               translate=self.language.text)
        self.addCleanup(popup.close)
        popup.open_at(self.window.screen().availableGeometry().bottomRight())
        popup.show()
        self.app.processEvents()
        return popup

    def test_both_languages_mixed_words_and_live_shortcut_find_original_action(self):
        popup = self.popup()
        for query, expected in (('измерить ребра', 'inspect_edges'), ('ГРЕБЕНКА', 'comb_analysis'),
                                ('плоскость ANGLE', 'angle'), ('Ctrl+Shift+K', 'angle'),
                                ('circle', 'circle'), ('центр масс', 'center')):
            with self.subTest(query=query):
                popup.query.setText(query)
                self.assertEqual(popup.results.currentItem().data(QtCore.Qt.UserRole), expected)
        popup.close()
        self.language.locale = 'Russian'
        self.language.translate(self.entries['center'])
        popup = self.popup()
        popup.query.setText('center OF mass')
        self.assertIn('Центр масс', popup.results.currentItem().text())
        popup.query.setText('plane at angle')
        self.assertIn('Плоскость под углом', popup.results.currentItem().text())
        QtTest.QTest.keyClick(popup.query, QtCore.Qt.Key_Return)
        self.assertIs(popup.action, self.entries['angle'])
        self.assertEqual(self.entries['angle'].text(), 'Plane at Angle')
        self.assertEqual(self.settings.value('commands/solid/recent'), ['angle'])

    def test_disabled_pins_and_history_are_not_shortcuts_around_availability(self):
        self.entries['fillet_selected'].setEnabled(False)
        self.settings.setValue('commands/solid/recent', ['missing', 'fillet_selected', 'angle', 'center'])
        popup = self.popup(lambda key, _: 'Select an edge' if key == 'angle' else '')
        self.assertEqual(popup.history.count(), 1)
        self.assertEqual(popup.history.item(0).data(QtCore.Qt.UserRole), 'center')
        QtTest.QTest.keyClick(popup.query, QtCore.Qt.Key_1, QtCore.Qt.AltModifier)
        self.assertTrue(popup.isVisible())
        self.assertIsNone(popup.action)
        popup.query.setText('angle')
        QtTest.QTest.keyClick(popup.query, QtCore.Qt.Key_Return)
        self.assertEqual(popup.details.text(), 'Select an edge')
        self.assertIsNone(popup.action)
        QtTest.QTest.keyClick(popup.query, QtCore.Qt.Key_P, QtCore.Qt.ControlModifier)
        self.assertNotIn('angle', read_palette_pins(self.settings, 'solid'))
        popup.query.clear()
        QtTest.QTest.keyClick(popup.query, QtCore.Qt.Key_2, QtCore.Qt.AltModifier)
        self.assertIs(popup.action, self.entries['circle_distance'])

    def test_grid_to_history_and_back_to_typing(self):
        self.settings.setValue('commands/solid/recent', ['center', 'circle'])
        popup = self.popup()
        QtTest.QTest.keyClick(popup.query, QtCore.Qt.Key_Down)
        self.assertIs(popup.focusWidget(), popup.grid.itemAt(0).widget())
        QtTest.QTest.keyClick(popup.focusWidget(), QtCore.Qt.Key_Right)
        self.assertIs(popup.focusWidget(), popup.grid.itemAt(1).widget())
        QtTest.QTest.keyClick(popup.focusWidget(), QtCore.Qt.Key_Down)
        self.assertIs(popup.focusWidget(), popup.history)
        QtTest.QTest.keyClicks(popup.history, 'f')
        self.assertEqual(popup.query.text(), 'f')
        self.assertIs(popup.focusWidget(), popup.query)
        popup.query.clear()
        popup.history.setCurrentRow(1)
        QtTest.QTest.keyClick(popup.history, QtCore.Qt.Key_Return)
        self.assertIs(popup.action, self.entries['circle'])
        self.assertEqual(popup.recent, ['circle', 'center'])

    def test_long_lists_scroll_pin_selection_survives_and_bounds_do_not_jump_off_screen(self):
        self.entries = {str(i): QtGui.QAction(f'Command {i}', self.window) for i in range(55)}
        self.settings.setValue('commands/solid/pinned', list(self.entries))
        popup = self.popup()
        bounds = self.window.screen().availableGeometry()
        self.assertGreater(popup.pin_scroll.verticalScrollBar().maximum(), 0)
        self.assertTrue(bounds.contains(popup.frameGeometry()))
        popup.query.setText('command')
        QtTest.QTest.keyClick(popup.query, QtCore.Qt.Key_PageDown)
        self.assertEqual(popup.results.currentRow(), 8)
        QtTest.QTest.keyClick(popup.query, QtCore.Qt.Key_End, QtCore.Qt.ControlModifier)
        self.assertEqual(popup.results.currentRow(), 54)
        QtTest.QTest.keyClick(popup.query, QtCore.Qt.Key_P, QtCore.Qt.ControlModifier)
        self.assertEqual(popup.results.currentItem().data(QtCore.Qt.UserRole), '54')
        self.assertNotIn('54', popup.pinned)
        QtTest.QTest.keyClick(popup.query, QtCore.Qt.Key_Home, QtCore.Qt.ControlModifier)
        self.assertEqual(popup.results.currentRow(), 0)
        for edge in (bounds.topLeft(), bounds.topRight(), bounds.bottomLeft(), bounds.bottomRight()):
            popup.open_at(edge)
            for query in ('no match', 'command 24', 'command', ''):
                popup.query.setText(query)
                self.app.processEvents()
                self.assertTrue(bounds.contains(popup.frameGeometry()))
                self.assertTrue(popup.rect().contains(popup.query.geometry()))
                self.assertGreater(popup.height(), popup.query.height())
        self.assertIsNone(popup.action)
