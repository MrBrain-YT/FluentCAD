"""Exercise the marking list through the popup window's real hit testing."""
import unittest

from PySide6 import QtCore, QtTest, QtWidgets
from shiboken6 import isValid

from UI.main.marking_menu import MarkingCommands, MarkingPopup


class PaintRecorder(QtCore.QObject):
    def __init__(self, widget):
        super().__init__(widget)
        self.painted = False
        widget.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.Paint:
            self.painted = True
        return False


class MarkingScrollTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.addCleanup(self.app.setWheelScrollLines, self.app.wheelScrollLines())
        self.app.setWheelScrollLines(1)
        self.window = QtWidgets.QWidget()
        self.window.show()
        self.calls = []
        menu = QtWidgets.QMenu(self.window)
        menu.addMenu('Select Other').addAction('Face 2')
        for index in range(1, 32):
            if index == 4:
                menu.addSeparator()
            action = menu.addAction(f'Action {index}')
            action.setEnabled(index != 1)
            action.triggered.connect(lambda checked=False, i=index: self.calls.append(i))
        popup = self.popup = MarkingPopup(self.window, MarkingCommands(menu, [None] * 8))
        popup.open_at(self.window.screen().availableGeometry().center())
        self.app.processEvents()
        self.handle = popup.windowHandle()
        self.buttons = popup.context_buttons
        self.viewport = popup.context_list.viewport()
        self.bar = popup.context_list.verticalScrollBar()

    def tearDown(self):
        if isValid(self.popup):
            self.popup.close()
        self.window.close()
        self.app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.app.processEvents()

    def center(self, button):
        return button.mapTo(self.popup, button.rect().center())

    def wheel(self, point, *, angle=0, pixels=0):
        # QTest.wheelEvent takes native window pixels, mouseMove takes logical ones.
        native_point = point * self.handle.devicePixelRatio()
        QtTest.QTest.wheelEvent(self.handle, native_point, QtCore.QPoint(0, angle), QtCore.QPoint(0, pixels))

    def assert_hover(self, *buttons):
        self.assertEqual([b for b in self.buttons if b.underMouse()], list(buttons))

    def test_wheel_repaints_overlap_and_click_hits_new_row_without_mouse_move(self):
        point = self.center(self.buttons[2])
        QtTest.QTest.mouseMove(self.handle, point)
        self.app.processEvents()
        self.assert_hover(self.buttons[2])
        # This row stays on screen and is never hovered. A grab() would force
        # a paint and hide regressions in the backing store's scroll path.
        recorder = PaintRecorder(self.buttons[5])
        self.wheel(point, angle=-120)
        self.app.processEvents()
        self.assertEqual(self.bar.value(), self.bar.singleStep())
        self.assertTrue(recorder.painted)
        self.assert_hover(self.buttons[3])
        self.assertEqual(self.calls, [])
        QtTest.QTest.mouseClick(self.handle, QtCore.Qt.LeftButton, pos=point)
        self.assertEqual(self.calls, [3])

    def test_pixel_scroll_across_divider_and_back_and_leave(self):
        point = self.center(self.buttons[3])
        divider = self.popup.context_rows.findChild(QtWidgets.QFrame, 'markingDivider')
        distance = self.center(divider).y() - point.y()
        QtTest.QTest.mouseMove(self.handle, point)
        self.wheel(point, pixels=-distance)
        self.assertEqual(self.bar.value(), distance)
        self.assertEqual(self.center(divider), point)
        self.assert_hover()
        QtTest.QTest.mouseClick(self.handle, QtCore.Qt.LeftButton, pos=point)
        self.assertEqual(self.calls, [])
        self.wheel(point, pixels=-distance)
        self.assert_hover(self.buttons[4])
        self.bar.setValue(0)
        self.assert_hover(self.buttons[3])
        QtTest.QTest.mouseMove(self.handle, self.center(self.popup.hub))
        self.assert_hover()
        self.bar.setValue(self.bar.maximum())
        self.assert_hover()

    def test_wheel_over_disabled_command_and_back_at_top(self):
        point = self.center(self.buttons[1])
        QtTest.QTest.mouseMove(self.handle, point)
        QtTest.QTest.mouseClick(self.handle, QtCore.Qt.LeftButton, pos=point)
        self.wheel(point, angle=-120)
        self.assertGreater(self.bar.value(), 0)
        self.assert_hover(self.buttons[2])
        self.wheel(point, angle=120)
        self.wheel(self.center(self.buttons[3]), angle=120)
        self.assertEqual(self.bar.value(), 0)
        self.assert_hover(self.buttons[3])
        self.assertEqual(self.calls, [])
        self.assertTrue(self.popup.isVisible())

    def test_scrollbar_drag_reaches_last_command(self):
        QtTest.QTest.mouseMove(self.handle, self.center(self.buttons[2]))
        option = QtWidgets.QStyleOptionSlider()
        self.bar.initStyleOption(option)
        style = QtWidgets.QStyle
        thumb = self.bar.style().subControlRect(style.CC_ScrollBar, option, style.SC_ScrollBarSlider, self.bar)
        start = self.bar.mapTo(self.popup, thumb.center())
        end = self.bar.mapTo(self.popup, QtCore.QPoint(thumb.center().x(), self.bar.height() - 1))
        QtTest.QTest.mouseMove(self.handle, start)
        QtTest.QTest.mousePress(self.handle, QtCore.Qt.LeftButton, pos=start)
        QtTest.QTest.mouseMove(self.handle, end)
        QtTest.QTest.mouseRelease(self.handle, QtCore.Qt.LeftButton, pos=end)
        self.assertEqual(self.bar.value(), self.bar.maximum())
        self.assertEqual(self.popup.context_rows.y(), -self.bar.maximum())
        self.assert_hover()
        self.assertEqual(self.calls, [])
        point = self.center(self.buttons[-1])
        QtTest.QTest.mouseMove(self.handle, point)
        self.assert_hover(self.buttons[-1])
        QtTest.QTest.mouseClick(self.handle, QtCore.Qt.LeftButton, pos=point)
        self.assertEqual(self.calls, [31])

    def test_partially_visible_row_does_not_jump_on_press(self):
        offset = self.buttons[2].geometry().center().y()
        self.bar.setValue(offset)
        point = self.viewport.mapTo(self.popup, QtCore.QPoint(self.viewport.width() // 2, 1))
        self.assertIs(self.popup.childAt(point), self.buttons[2])
        QtTest.QTest.mousePress(self.handle, QtCore.Qt.LeftButton, pos=point)
        self.assertEqual(self.bar.value(), offset)
        QtTest.QTest.mouseRelease(self.handle, QtCore.Qt.LeftButton, pos=point)
        self.assertEqual(self.calls, [2])
