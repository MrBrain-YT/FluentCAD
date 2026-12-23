"""Appearance search keeps usable drag targets visible in a short panel."""
from types import SimpleNamespace
import unittest

from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.appearance_dialog import AppearanceDialog, SwatchList


class AppearancePanelSearchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def panel(self):
        outer = QtWidgets.QScrollArea()
        outer.setWidgetResizable(True)
        outer.resize(300, 240)
        dialog = AppearanceDialog.__new__(AppearanceDialog)
        QtWidgets.QDialog.__init__(dialog)
        dialog.setWindowFlags(QtCore.Qt.Widget)
        outer.setWidget(dialog)
        self.addCleanup(outer.close)
        dialog.owner = SimpleNamespace(operation_scroll=outer)
        layout = QtWidgets.QVBoxLayout(dialog)
        header = QtWidgets.QLabel('Other appearance controls')
        header.setFixedHeight(201)
        layout.addWidget(header)
        dialog.search = QtWidgets.QLineEdit()
        layout.addWidget(dialog.search)
        dialog.library = SwatchList('Test appearance results')
        dialog.library.setFixedHeight(95)
        layout.addWidget(dialog.library)
        dialog.library.add_swatch('Copper', '#bc7652')
        dialog.library.add_swatch('Crimson', '#b62f3f')
        dialog.library.item(0).setHidden(True)
        dialog.empty_library = QtWidgets.QLabel()
        dialog.empty_library.hide()
        dialog.library_source = QtWidgets.QComboBox()
        dialog.library_source.addItem('All colors')
        dialog.translate = str
        dialog.search.textChanged.connect(dialog._filter_library)
        dialog.search.textEdited.connect(dialog._queue_library_result_visibility)
        outer.show()
        outer.activateWindow()
        QtTest.QTest.qWait(26)
        outer.ensureWidgetVisible(dialog.search, 0, 3)
        return outer, dialog

    def first_visible_position(self, scroll, dialog):
        row = next(dialog.library.item(i) for i in range(dialog.library.count())
                   if not dialog.library.item(i).isHidden())
        rect = dialog.library.visualItemRect(row)
        top = dialog.library.viewport().mapTo(scroll.viewport(), rect.topLeft())
        bottom = dialog.library.viewport().mapTo(scroll.viewport(), rect.bottomLeft())
        return top, bottom

    def test_typing_a_match_reveals_its_first_row_without_moving_keyboard_focus(self):
        scroll, dialog = self.panel()
        search = dialog.search
        before = scroll.verticalScrollBar().value()
        _, bottom = self.first_visible_position(scroll, dialog)
        self.assertGreaterEqual(bottom.y(), scroll.viewport().height())
        QtTest.QTest.mouseClick(search, QtCore.Qt.LeftButton)
        QtTest.QTest.keyClicks(search, 'Crimson')
        QtTest.QTest.qWait(25)
        self.assertTrue(search.hasFocus())
        self.assertEqual(search.text(), 'Crimson')
        self.assertGreater(scroll.verticalScrollBar().value(), before)
        top, bottom = self.first_visible_position(scroll, dialog)
        self.assertGreaterEqual(top.y(), 0)
        self.assertLess(bottom.y(), scroll.viewport().height())
        self.assertTrue(scroll.viewport().rect().contains(search.mapTo(scroll.viewport(), search.rect().center())))

    def test_programmatic_population_does_not_scroll_the_panel(self):
        scroll, dialog = self.panel()
        dialog.search.setFocus()
        before = scroll.verticalScrollBar().value()
        dialog.search.setText('Crimson')
        QtTest.QTest.qWait(25)
        self.assertEqual(scroll.verticalScrollBar().value(), before)
        self.assertEqual(dialog.library.item(1).text(), 'Crimson')
        self.assertFalse(dialog.library.item(1).isHidden())

    def test_no_result_does_not_scroll_unrelated_controls(self):
        scroll, dialog = self.panel()
        dialog.library.item(0).setHidden(True)
        dialog.library.item(1).setHidden(True)
        dialog.search.setText('unknown')
        dialog.search.setFocus()
        before = scroll.verticalScrollBar().value()
        dialog._queue_library_result_visibility(dialog.search.text())
        QtTest.QTest.qWait(25)
        self.assertEqual(scroll.verticalScrollBar().value(), before)
