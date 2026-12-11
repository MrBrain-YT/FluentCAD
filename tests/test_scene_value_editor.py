"""Visible extrusion dimensions are stable and retain exact input semantics."""
import os
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtTest, QtWidgets
from UI.main.expression_spinbox import ExpressionSpinBox
from UI.main.scene_value_editor import SceneValueEditor


class RecordingBadge(SceneValueEditor):
    def __init__(self, *args, **kwargs):
        self.events = []
        super().__init__(*args, **kwargs)

    def event(self, event):
        if event.type() in (QtCore.QEvent.Show, QtCore.QEvent.Hide, QtCore.QEvent.Move, QtCore.QEvent.ZOrderChange):
            self.events.append(event.type())
        return super().event(event)


class SceneValueEditorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def fixture(self):
        canvas = QtWidgets.QWidget()
        canvas.resize(500, 300)
        canvas.setFocusPolicy(QtCore.Qt.StrongFocus)
        display = [300., 200., .5]
        canvas.renderer = SimpleNamespace(
            SetWorldPoint=lambda *_: None, WorldToDisplay=lambda: None,
            GetDisplayPoint=lambda: tuple(display),
            GetActiveCamera=lambda: SimpleNamespace(GetPosition=lambda: (0, 0, 50),
                                                    GetDirectionOfProjection=lambda: (0, 0, -1)))
        canvas.ren_win = SimpleNamespace(GetSize=lambda: (750, 450))  # 150% backing size
        field = ExpressionSpinBox(canvas)
        field.setRange(-200, 200)
        field.setDecimals(3)
        field.setValue(12.)
        badge = RecordingBadge(canvas, field)
        self.addCleanup(canvas.close)
        self.addCleanup(badge.dispose)
        canvas.show()
        canvas.activateWindow()
        self.app.processEvents()
        badge.set_point((0, 0, 0))
        self.app.processEvents()
        return canvas, field, badge, display

    def test_drag_does_not_hide_or_restack_dimensions_when_clip_range_changes(self):
        _, field, badge, display = self.fixture()
        badge.events.clear()
        for i in range(10):
            # Valid front-facing point, alternately inside and outside solid clipping.
            display[:] = [304. + i * 4., 204., -.01 if i % 2 else 1.01]
            field.setValue(12 + i)
            badge.set_point((0, i, 0))
        self.assertTrue(badge.isVisible())
        self.assertEqual(badge.editor.value(), 21.)
        self.assertIn(QtCore.QEvent.Move, badge.events)
        for event in (QtCore.QEvent.Show, QtCore.QEvent.Hide, QtCore.QEvent.ZOrderChange):
            self.assertNotIn(event, badge.events)
        badge.events.clear()
        for _ in range(10):
            badge.set_point((0, 9, 0))
        self.assertEqual(badge.events, [])
        badge.set_point(None)
        self.assertFalse(badge.isVisible())

    def test_drag_paints_only_the_latest_value_with_the_next_arrow_position(self):
        _, field, badge, _ = self.fixture()
        badge.set_dragging(True)
        for value in (13., 14., 15.):
            field.setValue(value)
        self.assertEqual(badge.editor.value(), 12.)
        badge.set_point((0, 0, 0))
        self.assertEqual(badge.editor.value(), 15.)
        field.setValue(16.)
        badge.set_dragging(False)
        self.assertEqual(badge.editor.value(), 16.)

    def test_two_fields_remain_clickable_when_clamped_to_a_corner(self):
        canvas, field, primary, display = self.fixture()
        opposite = RecordingBadge(canvas, field, name='Opposite distance', opposite=True)
        self.addCleanup(opposite.dispose)
        display[:] = [890., -210., .5]
        primary.set_point((0, 0, 0))
        opposite.set_point((0, 0, 0), avoid=primary.geometry())
        self.assertFalse(primary.geometry().intersects(opposite.geometry()))
        for badge in (primary, opposite):
            self.assertTrue(canvas.rect().contains(badge.geometry()))

    def test_badge_does_not_cover_an_arrowhead_near_the_viewport_edge(self):
        canvas, _, badge, display = self.fixture()
        display[:] = [735., 16., .5]
        badge.set_point((0, 0, 0))
        tip = QtCore.QPoint(490, 289)
        self.assertTrue(canvas.rect().contains(badge.geometry()))
        self.assertFalse(badge.geometry().intersects(QtCore.QRect(tip - QtCore.QPoint(10, 10), QtCore.QSize(21, 21))))

    def test_click_to_replace_then_enter_or_escape_and_keep_document_units(self):
        canvas, field, badge, display = self.fixture()
        field.set_length_unit('in')
        field.load_parameter('depth', {'depth': 25.4})
        badge.sync_field()
        edit = badge.editor.lineEdit()
        QtTest.QTest.mouseClick(edit, QtCore.Qt.LeftButton)
        self.app.processEvents()
        self.assertIn('depth', edit.selectedText())
        # Enter commits to the linked field, but never accepts the operation.
        QtTest.QTest.keyClicks(edit, '1 / 2')
        old_pos = badge.pos()
        display[0] += 60.
        badge.set_point((0, 0, 0))
        self.assertEqual(badge.pos(), old_pos)
        QtTest.QTest.keyClick(edit, QtCore.Qt.Key_Return)
        self.assertAlmostEqual(field.value(), 12.7)
        self.assertTrue(edit.text().endswith(' in'))
        self.assertIs(QtWidgets.QApplication.focusWidget(), canvas)

        QtTest.QTest.mouseClick(edit, QtCore.Qt.LeftButton)
        self.app.processEvents()
        QtTest.QTest.keyClicks(edit, 'depth / 2')
        QtTest.QTest.keyClick(edit, QtCore.Qt.Key_Return)
        self.assertEqual(field.stored_expression(), 'depth / 2')  # same numeric value
        QtTest.QTest.mouseClick(edit, QtCore.Qt.LeftButton)
        self.app.processEvents()
        QtTest.QTest.keyClicks(edit, '4')
        QtTest.QTest.keyClick(edit, QtCore.Qt.Key_Escape)
        self.assertAlmostEqual(field.value(), 12.7)
        self.assertEqual(field.stored_expression(), 'depth / 2')
        self.assertIn('depth / 2', edit.text())

    def test_unfinished_expression_is_not_committed(self):
        canvas, field, badge, _ = self.fixture()
        edit = badge.editor.lineEdit()
        QtTest.QTest.mouseClick(edit, QtCore.Qt.LeftButton)
        self.app.processEvents()
        QtTest.QTest.keyClicks(edit, '5 /')
        QtTest.QTest.keyClick(edit, QtCore.Qt.Key_Return)
        self.assertEqual(field.value(), 12.)
        self.assertTrue(edit.hasFocus())
        self.assertIn('5 /', edit.text())
        canvas.setFocus()
        self.assertEqual(field.value(), 12.)
        self.assertIn('12', edit.text())


if __name__ == '__main__':
    unittest.main()
