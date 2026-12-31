"""Verify the pixels actually presented by the translucent marking popup."""
import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from shiboken6 import isValid

from UI.main.marking_menu import MarkingCommands, MarkingPopup
from UI.main.theme import apply_theme


class NativeMenuOwnerTest(unittest.TestCase):
    """Recreate the native sibling hierarchy of the CAD viewport without VTK."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_native_action_owner_does_not_promote_scroll_area_to_a_child_window(self):
        host = QtWidgets.QWidget()
        self.addCleanup(host.close)
        viewport = QtWidgets.QWidget(host)
        native_overlay = QtWidgets.QWidget(viewport)
        native_overlay.setAttribute(QtCore.Qt.WA_NativeWindow)
        host.show()
        menu = QtWidgets.QMenu(viewport)
        # Some platforms don't force native siblings automatically.
        menu.setAttribute(QtCore.Qt.WA_NativeWindow)
        menu.addMenu('Select Other').addAction('Face 2')
        for i in range(32):
            menu.addAction(f'Action {i}')
        popup = MarkingPopup(viewport, MarkingCommands(menu, [None] * 8))
        self.addCleanup(lambda: popup.close() if isValid(popup) else None)
        popup.open_at(host.screen().availableGeometry().center())
        self.app.processEvents()
        self.assertTrue(menu.testAttribute(QtCore.Qt.WA_NativeWindow))
        for widget in (popup.context_list, popup.context_list.viewport(),
                       popup.context_rows, popup.context_buttons[0]):
            self.assertFalse(widget.testAttribute(QtCore.Qt.WA_NativeWindow), widget.objectName())
        # The menu must not accumulate on the viewport when the popup closes.
        popup.close()
        self.app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.assertFalse(isValid(menu))


class MarkingPixelsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        if cls.app.platformName() != 'offscreen':
            raise unittest.SkipTest('Window pixel checks require QT_QPA_PLATFORM=offscreen')

    def setUp(self):
        self.addCleanup(self.app.setPalette, self.app.palette())
        self.addCleanup(self.app.setFont, self.app.font())
        self.window = QtWidgets.QWidget()
        self.addCleanup(self.window.close)
        apply_theme(self.window, dark=False)
        self.window.show()
        menu = QtWidgets.QMenu(self.window)
        menu.addMenu('Select Other').addAction('Face 2')
        for label in ('Split Face', 'Move / Copy', 'Extrude', 'Press Pull'):
            menu.addAction(label)
        for i in range(30):
            menu.addAction(f'Command {i}')
        popup = self.popup = MarkingPopup(self.window, MarkingCommands(menu, [None] * 8))
        self.addCleanup(lambda: popup.close() if isValid(popup) else None)
        popup.open_at(self.window.screen().availableGeometry().center())
        self.viewport = popup.context_list.viewport()
        self.bar = popup.context_list.verticalScrollBar()
        self.app.processEvents()
        self.assertEqual(self.bar.value(), 0)
        self.assertGreater(self.bar.maximum(), 0)

    def text_column(self):
        # QWidget.grab/render would repaint the rows, hiding stale backing-store pixels.
        self.app.processEvents()
        popup = self.popup
        first = popup.context_buttons[0]
        top = self.viewport.mapTo(popup, QtCore.QPoint())
        x = first.mapTo(popup, QtCore.QPoint()).x()
        rect = QtCore.QRect(x + 10, top.y(), first.width() - 40, self.viewport.height())
        self.assertTrue(popup.rect().contains(rect))
        window_id = popup.winId()
        self.assertTrue(window_id)  # A zero ID would request the entire screen.
        pixels = popup.screen().grabWindow(window_id, *rect.getRect())
        self.assertFalse(pixels.isNull())
        # Ignore light hover/background changes. Only dark glyphs remain black.
        return pixels.toImage().convertToFormat(QtGui.QImage.Format_Mono, QtCore.Qt.ThresholdDither)

    def check_scroll(self, scroll):
        first = self.popup.context_buttons[0]
        y = first.mapTo(self.viewport, QtCore.QPoint()).y()
        before = self.text_column()
        scale = before.devicePixelRatio()
        row = QtCore.QRect(0, round((y + 3) * scale), before.width(), round((first.height() - 6) * scale))
        scroll()
        after = self.text_column()
        # Keep the sample fixed on screen. Its new text was visible further down
        # the list before this short scroll, even for a fractional-row drag.
        self.assertGreater(self.bar.value(), 0)
        source = row.translated(0, round(self.bar.value() * scale))
        self.assertTrue(before.rect().contains(source))
        original, displayed = before.copy(row), after.copy(row)
        for sample in (original, displayed):
            self.assertTrue(any(sample.pixelColor(x, y) == QtCore.Qt.black
                                for y in range(sample.height()) for x in range(sample.width())),
                            'No text in the first row')
        self.assertNotEqual(original, displayed, 'The first row still displays the original text')
        # At fractional scales the two glyph baselines can round independently.
        offsets = (0,) if scale.is_integer() else (0, -1, 1)
        self.assertTrue(any(displayed == before.copy(source.translated(0, dy)) for dy in offsets),
                        'Visible command text did not follow the scrollbar')

    def test_wheel_changes_displayed_text(self):
        self.addCleanup(self.app.setWheelScrollLines, self.app.wheelScrollLines())
        self.app.setWheelScrollLines(1)
        handle = self.popup.windowHandle()
        point = self.viewport.mapTo(self.popup, self.viewport.rect().center())
        self.check_scroll(lambda: QtTest.QTest.wheelEvent(
            handle, point * handle.devicePixelRatio(), QtCore.QPoint(0, -120)))

    def test_thumb_drag_changes_displayed_text(self):
        bar = self.bar
        option = QtWidgets.QStyleOptionSlider()
        bar.initStyleOption(option)
        style = QtWidgets.QStyle
        thumb = bar.style().subControlRect(style.CC_ScrollBar, option, style.SC_ScrollBarSlider, bar)
        start = thumb.center()
        end = start + QtCore.QPoint(0, thumb.height() // 4)

        def drag():
            left, none = QtCore.Qt.LeftButton, QtCore.Qt.NoButton
            for kind, point, button, buttons in (
                (QtCore.QEvent.MouseButtonPress, start, left, left),
                (QtCore.QEvent.MouseMove, end, none, left),
                (QtCore.QEvent.MouseButtonRelease, end, left, none),
            ):
                event = QtGui.QMouseEvent(kind, point, bar.mapToGlobal(point), button, buttons, QtCore.Qt.NoModifier)
                self.app.sendEvent(bar, event)

        self.check_scroll(drag)
