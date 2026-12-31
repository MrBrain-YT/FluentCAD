"""Interaction and painting checks for the compact history strip."""
import unittest

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

import test_timeline_reference_ui as layout_fixture
from UI.main.icons import tool_icon
from UI.main.shell_language import ShellLanguage
from UI.main.theme import DARK, LIGHT, apply_theme, theme_palette
from UI.main.timeline_widget import (
    FILTER_HIDDEN_ROLE, GROUP_BOUNDARY_ROLE, GROUP_ROLE, START_ROLE,
    FeatureIconDelegate, TimelineList,
)


class TimelineStripTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def view(self, width=190):
        view = TimelineList()
        self.addCleanup(view.close)
        view.setFrameShape(QtWidgets.QFrame.NoFrame)
        view.setFlow(QtWidgets.QListView.LeftToRight)
        view.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        view.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        view.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        view.setIconSize(QtCore.QSize(17, 17))
        view.resize(width, 30)
        view.addItem('Start')
        view.item(0).setData(START_ROLE, True)
        for index in range(50):
            view.addItem(QtWidgets.QListWidgetItem(tool_icon('extrude'), f'Extrusion {index + 1}'))
        view.setCurrentRow(1)
        view.can_move_marker = lambda: True
        view.set_marker_row(3)
        view.show()
        self.app.processEvents()
        return view

    def test_hover_selection_and_right_click_are_independent(self):
        view = self.view()
        viewport = view.viewport()
        rect = view.visualItemRect(view.item(2))
        for colors in (LIGHT, DARK):
            with self.subTest(theme=colors['panel']):
                view.setPalette(theme_palette(colors))
                view.setCurrentRow(1, QtCore.QItemSelectionModel.ClearAndSelect)
                QtTest.QTest.mouseMove(viewport, view.visualItemRect(view.item(1)).center())
                original = viewport.grab(rect).toImage()
                QtTest.QTest.mouseMove(viewport, rect.center())
                hover = viewport.grab(rect).toImage()
                self.assertNotEqual(original, hover)
                self.assertEqual(view.selectedItems(), [view.item(1)])
                QtTest.QTest.mouseClick(viewport, QtCore.Qt.LeftButton, QtCore.Qt.ControlModifier, rect.center())
                self.assertNotEqual(hover, viewport.grab(rect).toImage())
                QtTest.QTest.mouseClick(viewport, QtCore.Qt.RightButton, pos=rect.center())
                self.assertEqual(sorted(view.row(item) for item in view.selectedItems()), [1, 2])
                self.assertEqual(view.marker_row, 3)

    def test_pixel_scroll_retargets_hover_and_preserves_history_and_selection(self):
        view = self.view()
        viewport = view.viewport()
        rect = view.visualItemRect(view.item(2))
        point = rect.center()
        QtTest.QTest.mouseMove(viewport, point)
        event = QtGui.QWheelEvent(QtCore.QPointF(point), QtCore.QPointF(viewport.mapToGlobal(point)),
                                  QtCore.QPoint(1, -rect.width()), QtCore.QPoint(),
                                  QtCore.Qt.NoButton, QtCore.Qt.NoModifier, QtCore.Qt.ScrollUpdate, False)
        self.app.sendEvent(viewport, event)
        self.assertEqual(view.horizontalScrollBar().value(), rect.width())
        self.assertEqual(view.hover_row, 3)
        self.assertEqual(view.currentRow(), 1)
        self.assertEqual(view.marker_row, 3)

    def test_marker_drag_projects_outside_row_and_skips_a_filtered_neighbor(self):
        view = self.view()
        view.item(1).setData(GROUP_ROLE, 'collapsed')
        view.item(1).setData(GROUP_BOUNDARY_ROLE, 2)
        view.item(2).setHidden(True)
        view.item(3).setData(FILTER_HIDDEN_ROLE, True)
        view.item(3).setHidden(True)
        view.set_marker_row(5)
        self.app.processEvents()
        marker = QtCore.QPoint(view._marker_x(5), 7)
        x = view.visualItemRect(view.item(4)).left() + 2
        self.assertEqual(view._boundary(QtCore.QPoint(x, -25))[0], 4)
        self.assertEqual(view._marker_target(QtCore.QPoint(x, 90)), 2)
        requests = []
        view.marker_requested.connect(requests.append)
        QtTest.QTest.mousePress(view.viewport(), QtCore.Qt.LeftButton, pos=marker)
        QtTest.QTest.mouseMove(view.viewport(), QtCore.QPoint(x, 12))
        self.assertEqual(view.track_row(), 2)
        self.assertFalse(requests)
        QtTest.QTest.mouseRelease(view.viewport(), QtCore.Qt.LeftButton, pos=QtCore.QPoint(x, -25))
        self.assertEqual(requests, [2])
        self.assertEqual(view.currentRow(), 1)

    def test_stationary_edge_scroll_and_escape_do_not_commit_preview(self):
        view = self.view()
        viewport = view.viewport()
        requests = []
        view.marker_requested.connect(requests.append)
        marker = QtCore.QPoint(view._marker_x(3), 9)
        edge = QtCore.QPoint(viewport.width() - 3, 10)
        QtTest.QTest.mousePress(viewport, QtCore.Qt.LeftButton, pos=marker)
        QtTest.QTest.mouseMove(viewport, edge)
        self.assertTrue(view._edge_timer.isActive())
        view._edge_timer.timeout.emit()
        view._edge_timer.timeout.emit()
        self.assertGreater(view.horizontalScrollBar().value(), 0)
        self.assertGreater(view.track_row(), 3)
        QtTest.QTest.keyClick(view, QtCore.Qt.Key_Escape)
        QtTest.QTest.mouseRelease(viewport, QtCore.Qt.LeftButton, pos=edge)
        self.assertFalse(view._edge_timer.isActive())
        self.assertFalse(requests)
        self.assertEqual(view.track_row(), 3)
        self.assertEqual(view.currentRow(), 1)

    def test_vertical_motion_on_a_hidden_boundary_does_not_change_the_step(self):
        view = self.view()
        view.item(2).setData(GROUP_ROLE, 'collapsed')
        view.item(2).setData(GROUP_BOUNDARY_ROLE, 4)
        view.item(3).setHidden(True)
        view.item(4).setHidden(True)
        self.app.processEvents()
        requests = []
        view.marker_requested.connect(requests.append)
        x = view._marker_x(3)
        QtTest.QTest.mousePress(view.viewport(), QtCore.Qt.LeftButton, pos=QtCore.QPoint(x, 6))
        QtTest.QTest.mouseMove(view.viewport(), QtCore.QPoint(x, 21))
        QtTest.QTest.mouseRelease(view.viewport(), QtCore.Qt.LeftButton, pos=QtCore.QPoint(x, 22))
        self.assertFalse(requests)
        self.assertEqual(view.track_row(), 3)

    def test_drag_image_includes_the_whole_partly_scrolled_cell_without_the_marker(self):
        view = self.view()
        view.set_marker_row(1)
        rect = view.visualItemRect(view.currentItem())
        first = view._drag_pixmap()
        self.assertEqual(first.devicePixelRatioF(), view.devicePixelRatioF())
        self.assertEqual(first.deviceIndependentSize().toSize(), rect.size())
        view.horizontalScrollBar().setValue(rect.center().x())
        view.set_marker_row(4)
        image = view._drag_pixmap().toImage()
        self.assertEqual(image, first.toImage())
        self.assertGreater(image.pixelColor(image.width() // 2, image.height() // 3).alpha(), 0)

    def test_return_arrow_does_not_cover_group_toggle_or_move_the_model(self):
        view = self.view(110)
        view.item(4).setData(GROUP_ROLE, 'expanded')
        view.item(50).setHidden(True)
        view.set_marker_row(50)
        self.app.processEvents()
        view.item(2).setSelected(True)
        requests = []
        view.marker_requested.connect(requests.append)
        arrow = view._marker_arrow(view._marker_x(50))
        toggle = FeatureIconDelegate.group_toggle_rect(view.visualItemRect(view.item(4)))
        self.assertFalse(arrow.intersects(toggle))
        self.assertIn('Scroll to history marker', view._tooltip_at(arrow.center()))
        QtTest.QTest.mouseClick(view.viewport(), QtCore.Qt.LeftButton, pos=arrow.center())
        self.assertEqual(view.horizontalScrollBar().value(), view.horizontalScrollBar().maximum())
        self.assertEqual(view._marker_x(50), view.viewport().rect().right())
        self.assertEqual(view.marker_row, 50)
        # A clipped marker leaves only its stem at the right edge.
        shot = view.viewport().grab()
        scale = shot.devicePixelRatioF()
        self.assertEqual(shot.toImage().pixelColor(round((view.viewport().width() - 8) * scale), round(2 * scale)),
                         view.palette().text().color())
        view.set_marker_row(0)
        arrow = view._marker_arrow(view._marker_x(0))
        QtTest.QTest.mouseClick(view.viewport(), QtCore.Qt.LeftButton, pos=arrow.center())
        self.assertEqual(view.horizontalScrollBar().value(), 0)
        self.assertEqual(view.marker_row, 0)
        self.assertFalse(requests)
        self.assertEqual(sorted(view.row(item) for item in view.selectedItems()), [1, 2])

    def test_real_strip_stays_one_row_with_large_text_and_rail_tracks_only_features(self):
        owner, _, _ = layout_fixture.TimelineReferenceTest.layout(self)
        self.addCleanup(self.app.setPalette, self.app.palette())
        apply_theme(owner.window, True)
        font = owner.window.font()
        font.setPointSizeF(18.)
        owner.window.setFont(font)
        owner.window.resize(325, 210)
        owner.window.show()
        self.app.processEvents()
        height = owner.timeline_strip.height()
        self.assertLessEqual(height, 36)
        view, rail = owner.timeline_widget, owner.timeline_scroll_rail
        self.assertFalse(rail.isVisible())
        view.addItems([str(i) for i in range(50)])
        self.app.processEvents()
        self.assertTrue(rail.isVisible())
        self.assertEqual(owner.timeline_strip.height(), height)
        self.assertEqual(rail.x(), view.x())
        self.assertEqual(rail.width(), view.width())
        self.assertLess(rail.geometry().bottom(), view.y())
        owner.window.resize(225, 210)
        self.app.processEvents()
        self.assertEqual(rail.width(), view.width())
        self.assertEqual(rail.pageStep(), view.horizontalScrollBar().pageStep())
        self.assertGreater(view.viewport().width(), view.visualItemRect(view.item(1)).width())

    def test_translated_tips_preserve_literal_names_and_hidden_group_error(self):
        owner, sketch, body = layout_fixture.TimelineReferenceTest.layout(self)
        language = owner.shell_language = ShellLanguage(owner)
        self.addCleanup(self.app.removeEventFilter, language)
        language.locale = 'Russian'
        view = owner.timeline_widget
        owner.compute_failure = owner.action_manager.parametric_graph, body.id, 'Housing <M8>\nInvalid dimension'
        owner.timeline_groups = [{'features': [sketch.id, body.id], 'name': 'A <B>', 'collapsed': True}]
        owner.refresh_timeline()
        owner.window.resize(380, 210)
        owner.window.show()
        self.app.processEvents()
        rect = view.visualItemRect(view.item(2))
        tip = view._tooltip_at(rect.center())
        self.assertIn('2–3 · A &lt;B&gt;', tip)
        self.assertIn('Invalid dimension', tip)
        self.assertIn('Housing &lt;M8&gt;', tip)
        toggle = FeatureIconDelegate.group_toggle_rect(rect).center()
        self.assertIn('Развернуть группу', view._tooltip_at(toggle))
        self.assertIn('Маркер истории', view._tooltip_at(QtCore.QPoint(view._marker_x(3), 7)))
        self.assertIn('правой кнопкой', view._tooltip_at(view.visualItemRect(view.item(1)).center()))
        owner.set_history_play_icon(True)
        self.assertIn('Приостановить', owner.history_play_button.toolTip())
        self.assertEqual(owner.history_play_button.accessibleName(), 'Пауза')
        self.assertEqual(owner.history_options.toolTip(), 'Настройки истории')
        language.locale = 'English'
        language.changed.emit()
        self.assertIn('Expand group', view._tooltip_at(toggle))
        self.assertIn('contains steps that need attention', view._tooltip_at(rect.center()))
        self.assertEqual(owner.history_options.toolTip(), 'Timeline settings')
        self.assertEqual(owner.history_play_button.toolTip(), 'Pause history preview')
        self.assertEqual(owner.history_play_button.accessibleName(), 'Pause')
        self.assertEqual(view.item(2).text(), 'A <B>')


if __name__ == '__main__':
    unittest.main()
