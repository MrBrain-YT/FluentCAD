"""Run real Qt mouse events through the viewport marking-menu event filter."""
import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.marking_menu import EAST, NORTH, NORTH_EAST, SOUTH, WEST, MarkingCommands, MarkingGesture, MarkingStroke


class MarkingMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.viewport = QtWidgets.QWidget()
        self.viewport.resize(590, 420)
        self.viewport.move(30, 20)
        self.viewport.show()
        self.enabled = True
        self.sketch = True
        self.calls = []
        self.origin = QtCore.QPoint(280, 150)
        self.gesture = MarkingGesture(self.viewport, self.build, enabled=lambda: self.enabled,
                                      has_sketch_level=lambda: self.sketch)
        self.app.processEvents()

    def tearDown(self):
        self.gesture.cancel()
        self.viewport.close()
        self.app.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        self.app.processEvents()

    def build(self, _):
        menu = QtWidgets.QMenu(self.viewport)
        menu.addAction('Orbit', lambda: self.calls.append('Orbit'))
        menu.addSeparator()
        submenu = menu.addMenu('Select Other')
        submenu.addAction('Face 2', lambda: self.calls.append('Face 2'))
        primary = [None] * 8
        sketch = [None] * 8 if self.sketch else None

        def action(name, checked=True):
            item = QtGui.QAction(name, menu)
            item.setEnabled(checked)
            item.triggered.connect(lambda: self.calls.append(name))
            return item

        primary[EAST], primary[WEST] = action('OK'), action('Cancel', False)
        if sketch is not None:
            sketch[NORTH], sketch[SOUTH], sketch[NORTH_EAST] = action('Finish'), action('Line'), action('Rectangle')
        return MarkingCommands(menu, primary, sketch)

    def stroke(self, *points):
        right = QtCore.Qt.RightButton
        QtTest.QTest.mousePress(self.viewport, right, pos=self.origin)
        for point in points[:-1]:
            QtTest.QTest.mouseMove(self.viewport, self.origin + QtCore.QPoint(*point))
        endpoint = self.origin + QtCore.QPoint(*points[-1]) if points else self.origin
        QtTest.QTest.mouseRelease(self.viewport, right, pos=endpoint)
        self.app.processEvents()

    def test_right_click_has_radial_and_visible_context_then_escape(self):
        self.stroke()
        popup = self.gesture.popup
        self.assertTrue(popup.isVisible())
        # Transparent radial gaps must not acquire a rectangular native shadow.
        self.assertTrue(popup.windowFlags() & QtCore.Qt.NoDropShadowWindowHint)
        self.assertTrue(popup.testAttribute(QtCore.Qt.WA_TranslucentBackground))
        self.assertTrue(popup.context_list.isVisible())
        self.assertTrue(popup.radial_buttons[False, SOUTH].isVisible())
        self.assertEqual(popup.context_rows.findChild(QtWidgets.QToolButton, 'markingContextItem').text(), 'Orbit')
        QtTest.QTest.keyClick(popup.hub, QtCore.Qt.Key_Escape)
        self.assertFalse(popup.isVisible())
        self.assertEqual(self.calls, [])

    def test_short_stroke_from_active_tool_runs_ok_but_never_disabled_cancel(self):
        self.sketch = False
        self.stroke((44, 1))
        self.assertEqual(self.calls, ['OK'])
        self.assertIsNone(self.gesture.popup)
        self.stroke((-48, 0))
        self.assertEqual(self.calls, ['OK'])
        self.assertFalse(self.gesture.popup.radial_buttons[False, WEST].isEnabled())

    def test_second_level_straight_down_then_northeast_and_return_strokes(self):
        self.stroke((0, 64))
        self.assertEqual(self.calls, ['Line'])
        self.stroke((0, 20), (30, -13))
        self.assertEqual(self.calls, ['Line', 'Rectangle'])
        self.stroke((0, 22), (0, -9))
        self.assertEqual(self.calls, ['Line', 'Rectangle', 'Finish'])
        self.assertIsNone(self.gesture.popup)

    def test_click_can_enter_sketch_go_back_and_trigger_inline_command(self):
        self.stroke()
        popup = self.gesture.popup
        popup.radial_buttons[False, SOUTH].click()
        self.assertTrue(popup.second)
        self.assertEqual(popup.radial_buttons[True, NORTH].text(), 'Finish')
        popup.hub.click()
        self.assertFalse(popup.second)
        popup.context_rows.findChild(QtWidgets.QToolButton, 'markingContextItem').click()
        self.assertEqual(self.calls, ['Orbit'])
        self.assertFalse(popup.isVisible())

    def test_sketch_branch_opens_when_pointer_enters_it(self):
        self.stroke()
        popup = self.gesture.popup
        branch = popup.radial_buttons[False, SOUTH]
        pos = QtCore.QPointF(branch.rect().center())
        hover = QtGui.QEnterEvent(pos, pos, QtCore.QPointF(branch.mapToGlobal(pos.toPoint())))
        self.app.sendEvent(branch, hover)
        self.app.processEvents()
        self.assertTrue(popup.second)
        self.assertEqual(self.calls, [])

    def test_sector_can_be_clicked_between_hub_and_label(self):
        self.sketch = False
        self.stroke()
        popup = self.gesture.popup
        page = popup.primary
        btn = popup.radial_buttons[False, EAST]
        # Give the test a wide enough gap to exercise the actual sector.
        page.setMinimumWidth(440)
        popup.adjustSize()
        point = QtCore.QPoint(btn.x() - 1, popup.hub.geometry().center().y())
        self.assertEqual(page.sector_at(QtCore.QPointF(point)), EAST)
        QtTest.QTest.mouseClick(page, QtCore.Qt.LeftButton, pos=point)
        self.assertEqual(self.calls, ['OK'])

    def test_context_submenu_keeps_real_native_actions(self):
        self.stroke()
        popup = self.gesture.popup
        rows = popup.context_rows.findChildren(QtWidgets.QToolButton, 'markingContextItem')
        self.assertIsNotNone(rows[1].menu())
        rows[1].menu().actions()[0].trigger()
        self.assertEqual(self.calls, ['Face 2'])
        self.assertFalse(popup.isVisible())

    def test_menu_keyboard_anchor_is_clamped_at_screen_edge(self):
        screen = self.viewport.screen().availableGeometry()
        event = QtGui.QContextMenuEvent(QtGui.QContextMenuEvent.Keyboard,
                                         self.viewport.mapFromGlobal(screen.bottomRight()), screen.bottomRight())
        self.app.sendEvent(self.viewport, event)
        popup = self.gesture.popup
        self.assertTrue(screen.contains(popup.frameGeometry()))

    def test_disabled_view_does_not_intercept_or_open_a_menu(self):
        self.enabled = False
        self.stroke((57, 0))
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.gesture.popup)

    def test_stroke_latches_entry_on_first_segment_even_if_direction_changes(self):
        stroke = MarkingStroke(QtCore.QPointF(), 16)
        self.assertEqual(stroke.update(QtCore.QPointF(0, 7), allow_sketch=True), (False, None))
        self.assertEqual(stroke.update(QtCore.QPointF(0, 18), allow_sketch=True), (True, None))
        self.assertEqual(stroke.update(QtCore.QPointF(30, -14), allow_sketch=True), (True, NORTH_EAST))
        other = MarkingStroke(QtCore.QPointF(), 16)
        self.assertEqual(other.update(QtCore.QPointF(22, 0), allow_sketch=True), (False, EAST))
        self.assertEqual(other.update(QtCore.QPointF(0, 65), allow_sketch=True), (False, SOUTH))


if __name__ == '__main__':
    unittest.main()
