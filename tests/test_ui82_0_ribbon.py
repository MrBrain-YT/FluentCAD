"""Offscreen interaction tests for the adaptive ribbon popups."""
import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.ribbon_group import RibbonGroup
from UI.main.ribbon_overflow import RibbonOverflow
from UI.main.theme import apply_theme


class AdaptiveRibbonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.addCleanup(self.app.setPalette, self.app.palette())
        self.scroll = QtWidgets.QScrollArea()
        self.addCleanup(self.scroll.deleteLater)
        self.addCleanup(self.scroll.close)
        ribbon = QtWidgets.QFrame()
        layout = QtWidgets.QHBoxLayout(ribbon)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(2)
        self.group = RibbonGroup('Create', None, 'toolbar/sketch/create')
        self.menu = self.group.menu
        layout.addWidget(self.group)
        commands = [('line', 'Line'), ('rectangle', '2-point rectangle'), ('circle', 'Center circle'),
                    ('curve', '3-Point Arc'), ('center_arc', 'Center Point Arc'), ('polygon', 'Inscribed polygon'),
                    ('slot', 'Center-to-center slot'), ('slot_arc', 'Arc slot'), ('sketch_text', 'Text'),
                    ('dimension', 'Sketch Dimension'), ('project', 'Project Entities')]
        commands += [(f'item_{i}', f'Operation {i}') for i in range(120)]
        for key, name in commands:
            action = self.menu.addAction(name)
            action.setProperty('toolKey', key)
            if key in ('curve', 'center_arc'):
                action.setProperty('commandFamily', 'Arc')
        self.group.populate({'line', 'rectangle'})
        self.other = RibbonGroup('Modify', None, 'toolbar/sketch/modify')
        self.other.menu.addAction('Long operation name ' * 10).setProperty('toolKey', 'trim')
        self.other.populate({'trim'})
        layout.addWidget(self.other)
        layout.addStretch()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(ribbon)
        self.overflow = RibbonOverflow(self.scroll, ribbon)
        self.panel = self.overflow.panel_menus[self.group]
        apply_theme(self.scroll, dark=False)
        self.scroll.resize(600, 110)
        self.scroll.show()
        self.settle()

    def settle(self):
        for _ in range(5):
            self.app.processEvents()

    def open(self, menu):
        self.addCleanup(menu.close)
        menu.popup(QtCore.QPoint(24, 132))
        self.settle()
        self.assertTrue(menu.isVisible())

    def assert_all_rows(self, menu, original):
        self.assertEqual(menu.actions(), original)
        self.assertTrue(menu.screen().availableGeometry().contains(menu.geometry()))
        self.assertFalse(any(bar.isVisible() for bar in menu.findChildren(QtWidgets.QScrollBar)))
        for action in original:
            if action.isSeparator():
                continue
            row = menu.actionGeometry(action)
            self.assertTrue(row.isValid() and menu.rect().contains(row), (action.text(), row, menu.size()))
            self.assertIs(menu.actionAt(row.center()), action)
            self.assertFalse(menu.search.geometry().intersects(row))
            self.assertFalse(menu.category.geometry().intersects(row))

    def test_all_columns_are_visible_before_and_after_wheel_keyboard_and_search(self):
        menu = self.menu
        original = menu.actions()
        self.open(menu)
        self.assert_all_rows(menu, original)
        positions = [menu.actionGeometry(a) for a in original]
        self.assertGreater(positions[-1].left(), positions[0].left())
        center = menu.rect().center()
        wheel = QtGui.QWheelEvent(center, menu.mapToGlobal(center), QtCore.QPoint(), QtCore.QPoint(0, -120),
                                  QtCore.Qt.NoButton, QtCore.Qt.NoModifier, QtCore.Qt.NoScrollPhase, False)
        self.app.sendEvent(menu, wheel)
        self.assertEqual([menu.actionGeometry(a) for a in menu.actions()], positions)
        QtTest.QTest.keyClick(menu, QtCore.Qt.Key_Home)
        self.assertIs(menu.activeAction(), original[0])
        QtTest.QTest.keyClick(menu, QtCore.Qt.Key_PageDown)
        self.assertGreater(menu.actionGeometry(menu.activeAction()).left(), positions[0].left())
        QtTest.QTest.keyClick(menu, QtCore.Qt.Key_PageUp)
        self.assertIs(menu.activeAction(), original[0])
        QtTest.QTest.keyClick(menu, QtCore.Qt.Key_End)
        self.settle()
        self.assertIs(menu.activeAction(), original[-1])
        self.assert_all_rows(menu, original)
        menu.search.setText('operation')
        self.assert_all_rows(menu, [self.group.commands[f'item_{i}'] for i in range(120)])
        menu.search.setText('operation 117')
        self.assertEqual(menu.actions(), [self.group.commands['item_117']])
        menu.search.clear()
        self.assert_all_rows(menu, original)
        last = self.group.commands['item_119']
        self.assertTrue(menu.actionGeometry(last).contains(menu.options_rect(last)))
        spy = QtTest.QSignalSpy(last.triggered)
        QtTest.QTest.mouseClick(menu, QtCore.Qt.LeftButton, pos=menu.actionGeometry(last).center())
        self.assertEqual(spy.count(), 1)
        self.assertFalse(menu.isVisible())
        self.assertEqual(menu.actions(), original)
        self.open(menu)
        self.assert_all_rows(menu, original)

    def test_submenus_open_from_both_ends_of_a_multicolumn_menu(self):
        menu = self.menu
        self.open(menu)
        arc = next(a for a in menu.actions() if a.text() == 'Arc')
        for action in (menu.actions()[-1], arc):
            child = action.menu()
            original = child.actions()
            menu.setActiveAction(action)
            QtTest.QTest.keyClick(menu, QtCore.Qt.Key_Right)
            self.settle()
            self.assertTrue(child.isVisible())
            self.assertTrue(child.screen().availableGeometry().contains(child.geometry()))
            self.assertEqual(child.actions(), original)
            for entry in original:
                self.assertIs(child.actionAt(child.actionGeometry(entry).center()), entry)
            QtTest.QTest.keyClick(child, QtCore.Qt.Key_Escape)
            self.assertFalse(child.isVisible())
            self.assertTrue(menu.isVisible())

    def test_section_filter_fits_before_and_after_selection_in_all_themes(self):
        menu = self.menu
        for dark, contrast in ((False, False), (True, False), (True, True)):
            apply_theme(self.scroll, dark=dark, high_contrast=contrast)
            self.open(menu)
            combo = menu.category
            self.assertEqual(combo.currentText(), 'All sections')
            combo.showPopup()
            self.settle()
            self.assertGreaterEqual(combo.view().viewport().width(), combo.view().sizeHintForColumn(0))
            self.assertFalse(any(bar.isVisible() for bar in menu.findChildren(QtWidgets.QScrollBar)))
            combo.hidePopup()
            for label in ('All sections', 'Circles and arcs', 'All sections'):
                with self.subTest(dark=dark, contrast=contrast, label=label):
                    combo.setCurrentText(label)
                    self.settle()
                    self.assertEqual(combo.currentText(), label)
                    self.assertTrue(menu.rect().contains(combo.geometry()))
                    self.assertFalse(combo.geometry().intersects(menu.search.geometry()))
                    option = QtWidgets.QStyleOptionComboBox()
                    combo.initStyleOption(option)
                    style = QtWidgets.QStyle
                    field = combo.style().subControlRect(style.CC_ComboBox, option, style.SC_ComboBoxEditField, combo)
                    self.assertGreaterEqual(field.width(), combo.fontMetrics().horizontalAdvance(label))
                    self.assertFalse(any(bar.isVisible() for bar in menu.findChildren(QtWidgets.QScrollBar)))
            menu.close()

    def test_long_translated_command_fits_beside_pin_and_options(self):
        action = self.group.commands['line']
        action.setText('Восстановить поверхность внутри выбранного контура…')
        # Leave one full-width column for the translated title.
        for key, command in self.group.commands.items():
            if key.startswith('item_'):
                command.setVisible(False)
        self.open(self.menu)
        option = QtWidgets.QStyleOptionMenuItem()
        self.menu.initStyleOption(option, action)
        self.assertEqual(option.text, action.text())
        self.assertGreater(self.menu.pin_rect(action).left(), option.fontMetrics.horizontalAdvance(action.text()))

    def test_narrow_pin_column_discloses_the_full_translated_title(self):
        title = 'Восстановить поверхность внутри выбранного контура… ' * 6
        self.group.commands['line'].setText(title)
        menu = self.menu.actions()[-1].menu()
        self.open(menu)
        toggle = self.group.pin_actions['line']
        row = menu.actionGeometry(toggle)
        option = QtWidgets.QStyleOptionMenuItem()
        menu.initStyleOption(option, toggle)
        self.assertNotEqual(option.text, title)
        point = row.center()
        self.addCleanup(QtWidgets.QToolTip.hideText)
        self.app.sendEvent(menu, QtGui.QHelpEvent(QtCore.QEvent.ToolTip, point, menu.mapToGlobal(point)))
        self.assertEqual(QtWidgets.QToolTip.text(), title)

    def test_nested_search_dispatches_exactly_once_and_leaves_other_menu_untouched(self):
        active = self.group.commands['center_arc']
        spy = QtTest.QSignalSpy(active.triggered)
        for menu, other in ((self.menu, self.panel), (self.panel, self.menu)):
            before, untouched = menu.actions(), other.actions()
            arc = next(a.menu() for a in before if a.text() == 'Arc')
            self.open(menu)
            QtTest.QTest.keyClicks(menu, 'center point arc')
            self.assertEqual(menu.actions(), [active])
            self.assertIs(menu.activeAction(), active)
            self.assertIn(active, arc.actions())
            self.assertEqual(other.actions(), untouched)
            self.assertTrue(all(action.isVisible() for action in self.group.commands.values()))
            QtTest.QTest.keyClick(menu.search, QtCore.Qt.Key_Return)
            self.settle()
            self.assertFalse(menu.isVisible())
            self.assertEqual(menu.actions(), before)
            self.assertFalse(menu.search.text())
        self.assertEqual(spy.count(), 2)

    def test_sections_and_bilingual_queries_do_not_change_shortcuts(self):
        action = self.group.commands['slot_arc']
        action.setProperty('shortcutLabel', 'Ctrl+Shift+K')
        self.open(self.menu)
        self.menu.category.setCurrentText('Slots')
        self.assertEqual(self.menu.actions(), [self.group.commands['slot'], action])
        self.menu.search.setText('arc')
        self.assertEqual(self.menu.actions(), [action])
        QtTest.QTest.keyClick(self.menu.search, QtCore.Qt.Key_Escape)
        self.assertEqual(self.menu.category.currentText(), 'Slots')
        QtTest.QTest.keyClick(self.menu.search, QtCore.Qt.Key_Escape)
        self.assertEqual(self.menu.category.currentIndex(), 0)
        self.menu.search.setText('Ctrl+Shift+K')
        self.assertIs(self.menu.activeAction(), action)
        self.assertTrue(action.shortcut().isEmpty())
        self.menu.search.setText('прямоугольник')
        rectangle = self.group.commands['rectangle']
        self.assertEqual(self.menu.actions(), [rectangle])
        self.menu.close()
        self.group.set_language(lambda text: 'Поиск команд' if text == 'Search commands' else text, 'Russian')
        self.open(self.panel)
        self.assertEqual(self.panel.search.placeholderText(), 'Поиск команд')
        self.assertEqual(self.panel.category.currentText(), 'Все разделы')
        self.panel.search.setText('2-point rectangle')
        self.assertEqual(self.panel.actions(), [rectangle])
        self.assertEqual(rectangle.text(), 'Прямоугольник по двум точкам')
        self.panel.close()
        self.group.set_language(lambda text: text, 'English')
        self.assertEqual(rectangle.text(), '2-point rectangle')

    def test_pin_hit_area_and_pin_menu_share_one_toggle(self):
        action = self.group.commands['item_117']
        spy = QtTest.QSignalSpy(action.triggered)
        pinning = self.panel.actions()[-1].menu()
        toggle = self.group.pin_actions['item_117']
        self.open(self.menu)
        self.assertFalse(self.menu.pin_rect(action).intersects(self.menu.options_rect(action)))
        QtTest.QTest.mouseClick(self.menu, QtCore.Qt.LeftButton, pos=self.menu.pin_rect(action).center())
        self.assertTrue(toggle.isChecked())
        self.assertIn('item_117', self.group.buttons)
        self.assertTrue(self.menu.isVisible())
        self.menu.close()
        self.open(pinning)
        self.assert_all_rows(pinning, list(self.group.pin_actions.values()))
        pinning.search.setText('operation 117')
        self.assertEqual(pinning.actions(), [toggle])
        QtTest.QTest.keyClick(pinning.search, QtCore.Qt.Key_Return)
        self.assertFalse(toggle.isChecked())
        self.assertNotIn('item_117', self.group.buttons)
        self.assertEqual(spy.count(), 0)

    def test_unavailable_and_empty_results_cannot_run(self):
        action = self.group.commands['item_119']
        spy = QtTest.QSignalSpy(action.triggered)
        self.group.set_command_availability(lambda key: 'Unavailable' if key == 'item_119' else '')
        self.open(self.menu)
        self.menu.search.setText('operation 119')
        self.assertEqual(self.menu.actions(), [action])
        self.assertTrue(self.menu.pin_rect(action).isEmpty())
        self.assertTrue(self.menu.options_rect(action).isEmpty())
        QtTest.QTest.keyClick(self.menu.search, QtCore.Qt.Key_Return)
        self.assertTrue(self.menu.isVisible())
        self.menu.search.setText('no-such-command')
        empty, = self.menu.actions()
        self.assertFalse(empty.isEnabled())
        self.assertIsNone(self.menu.activeAction())
        QtTest.QTest.keyClick(self.menu.search, QtCore.Qt.Key_Return)
        self.assertEqual(spy.count(), 0)

    def test_long_titles_keep_options_on_screen_in_both_themes(self):
        action = self.group.commands['line']
        action.setText('Line ' * 120)
        action.setProperty('shortcutLabel', 'Ctrl+Shift+F11')
        for dark in (True, False):
            apply_theme(self.scroll, dark=dark)
            self.open(self.menu)
            self.assertTrue(self.menu.screen().availableGeometry().contains(self.menu.geometry()))
            dots = self.menu.options_rect(action)
            self.assertTrue(self.menu.rect().contains(dots))
            self.assertIs(self.menu.actionAt(dots.center()), action)
            self.assertFalse(self.menu.grab().isNull())
            self.menu.close()

    def test_reflow_with_pin_labels_closes_folded_popup_and_keeps_first_pins(self):
        self.group.configure_pins(True, 32)
        self.other.configure_pins(True, 32)
        self.settle()
        self.open(self.other.menu)
        self.scroll.resize(204, 110)
        self.settle()
        self.assertIn(self.other, self.overflow.folded)
        self.assertFalse(self.other.menu.isVisible())
        self.assertTrue(self.group.buttons['line'].isVisible())
        self.assertEqual(self.scroll.horizontalScrollBar().maximum(), 0)
        self.scroll.resize(600, 110)
        self.settle()
        self.assertFalse(self.overflow.folded)
        self.assertTrue(self.other.buttons['trim'].isVisible())

    def test_caption_mouse_popup_and_right_click_do_not_trigger_command(self):
        self.addCleanup(self.menu.close)
        QtTest.QTest.mouseClick(self.group.label, QtCore.Qt.LeftButton)
        self.assertTrue(self.menu.isVisible())
        self.assertTrue(self.group.label.property('popupOpen'))
        action = self.group.commands['rectangle']
        spy = QtTest.QSignalSpy(action.triggered)
        QtTest.QTest.mouseClick(self.menu, QtCore.Qt.RightButton, pos=self.menu.actionGeometry(action).center())
        self.assertTrue(self.menu._options.isVisible())
        self.assertEqual(self.menu._pin_here.data(), 'rectangle')
        self.assertEqual(spy.count(), 0)
        self.menu.close()
        self.assertFalse(self.group.label.property('popupOpen'))
