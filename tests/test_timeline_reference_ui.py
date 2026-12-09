"""Fusion-style feature strip: compact icons and non-destructive history movement."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtTest, QtWidgets
from UI.main.content import LayoutManager
from UI.main.icons import tool_icon
from UI.main.timeline_widget import GROUP_ROLE, TimelineList
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


class TimelineReferenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_feature_label_is_accessible_without_widening_the_icon(self):
        timeline = TimelineList()
        self.addCleanup(timeline.close)
        timeline.setIconSize(QtCore.QSize(18, 18))
        for title in ('First', 'A very long feature name that must fit in one icon cell'):
            timeline.addItem(QtWidgets.QListWidgetItem(tool_icon('extrude'), title))
        timeline.show()
        self.app.processEvents()
        self.assertEqual(timeline.sizeHintForColumn(0), 26)
        self.assertEqual(timeline.item(1).text(), 'A very long feature name that must fit in one icon cell')

    def test_dragging_marker_uses_boundary_not_feature_reorder(self):
        timeline = TimelineList()
        self.addCleanup(timeline.close)
        timeline.resize(400, 40)
        timeline.setFlow(QtWidgets.QListView.LeftToRight)
        timeline.setWrapping(False)
        for title in ('Start', 'Profile', 'Extrude', 'Fillet'):
            timeline.addItem(QtWidgets.QListWidgetItem(tool_icon('feature'), title))
        timeline.show()
        self.app.processEvents()
        timeline.can_move_marker = lambda: True
        timeline.set_marker_row(3)
        requests = []
        timeline.marker_requested.connect(requests.append)
        current = timeline.currentRow()
        start = QtCore.QPoint(timeline._marker_x(3), 9)
        target = QtCore.QPoint(timeline._marker_x(1) - 2, 9)
        QtTest.QTest.mousePress(timeline.viewport(), QtCore.Qt.LeftButton, pos=start)
        QtTest.QTest.mouseMove(timeline.viewport(), target)
        self.assertEqual(requests, [])
        QtTest.QTest.mouseRelease(timeline.viewport(), QtCore.Qt.LeftButton, pos=target)
        self.assertEqual(requests, [1])
        self.assertEqual(timeline.currentRow(), current)

    def test_collapsed_group_trailing_boundary_represents_hidden_members(self):
        timeline = TimelineList()
        self.addCleanup(timeline.close)
        timeline.resize(400, 40)
        timeline.setFlow(QtWidgets.QListView.LeftToRight)
        timeline.setWrapping(False)
        timeline.addItems(['Start', 'Group', 'Hidden', 'Visible'])
        timeline.item(1).setData(GROUP_ROLE, 'collapsed')
        timeline.item(2).setHidden(True)
        timeline.show()
        self.app.processEvents()
        self.assertEqual(timeline._marker_x(1), timeline._marker_x(2))
        point = QtCore.QPoint(timeline._marker_x(1) - 1, 10)
        self.assertEqual(timeline._marker_target(point), 2)

    def layout(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        widget = QtWidgets.QWidget(owner.window)
        owner.window.setCentralWidget(widget)
        owner.main_layout = QtWidgets.QVBoxLayout(widget)
        owner.tool_tabs = QtWidgets.QTabWidget(widget)
        owner.model_commands = QtWidgets.QWidget(widget)
        owner.model_browser = Mock(object_rows={})
        owner.shortcuts = []
        owner.timeline_preview = None
        manager = owner.action_manager = ActionManager(Mock(actors={}))
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Profile', 'planar_sketch', {
            'entities': [{'type': 'circle', 'center': [0, 0], 'radius': 1}],
        }, plane.id)
        extrusion = Feature.create('Extrusion', 'extrude', {'distance': 5}, sketch.id)
        manager.parametric_graph = FeatureGraph([plane, sketch, extrusion])
        owner.add_timeline()
        owner.refresh_timeline()
        return owner, sketch, extrusion

    def test_marker_rolls_back_without_changes_to_graph_or_undo(self):
        owner, sketch, _ = self.layout()
        graph = owner.action_manager.parametric_graph
        before = graph.to_data()
        self.assertEqual(owner.timeline_widget.marker_row, 3)
        with patch('UI.main.content.TimelinePreview') as preview:
            owner.move_history_marker(2)
            self.assertEqual(owner.timeline_widget.marker_row, 2)
            self.assertTrue(owner.action_manager.interaction_locked)
            preview.return_value.show.assert_called_with(2)
            owner.move_history_marker(3)
            preview.return_value.close.assert_called_once_with()
        self.assertFalse(owner.action_manager.interaction_locked)
        self.assertIs(owner.action_manager.parametric_graph, graph)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(owner.action_manager.graph_undo, [])

    def test_selection_set_uses_the_mapped_browser_object(self):
        owner, sketch, _ = self.layout()
        key = ('sketch', sketch.id)
        owner.model_browser.object_rows = {key: Mock()}
        owner.select_project_objects = Mock()
        owner.selection_sets = Mock()

        def choose_set(menu, _position):
            self.assertEqual(menu.actions()[0].text(), 'Create Selection Set')
            return menu.actions()[0]

        with patch.object(owner, 'execute_timeline_menu', choose_set):
            owner.parametric_context_menu(1, QtCore.QPoint())
        owner.select_project_objects.assert_called_once_with([key])
        owner.selection_sets.save_selected.assert_called_once_with()

    def test_context_menu_places_edit_rename_and_marker_in_reference_order(self):
        owner, sketch, _ = self.layout()
        order = []

        def choose_profile(menu, _position):
            order.extend(action.text() for action in menu.actions() if not action.isSeparator())
            return next(action for action in menu.actions() if action.text() == 'Edit Profile Sketch')

        owner.edit_project_sketch = Mock()
        with (patch.object(owner, 'execute_timeline_menu', choose_profile),
              patch.object(QtWidgets.QMessageBox, 'warning') as warning):
            owner.parametric_context_menu(2, QtCore.QPoint())
            self.assertFalse(warning.called, warning.call_args)
        self.assertEqual(order[:5], ['Edit Feature', 'Edit Profile Sketch', 'Rename', 'Delete', 'Roll History Marker Here'])
        owner.edit_project_sketch.assert_called_once_with(sketch)


if __name__ == '__main__':
    unittest.main()
