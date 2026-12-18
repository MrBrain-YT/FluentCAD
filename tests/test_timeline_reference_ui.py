"""Fusion-style feature strip: compact icons and non-destructive history movement."""
import os
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from UI.main.content import LayoutManager
from UI.main.icons import tool_icon
from UI.main.timeline_widget import (GROUP_ROLE, GROUP_STATUS_ROLE, START_ROLE, FeatureIconDelegate,
                                     TimelineList, timeline_control_icon)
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
        self.assertEqual(timeline.sizeHintForColumn(0), 22)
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
        self.assertEqual(timeline.track_row(), 1)
        self.assertEqual(timeline.marker_row, 3)
        self.assertEqual(requests, [])
        QtTest.QTest.mouseRelease(timeline.viewport(), QtCore.Qt.LeftButton, pos=target)
        self.assertEqual(requests, [1])
        self.assertEqual(timeline.currentRow(), current)

    def test_history_controls_use_themes_and_have_distinct_step_and_jump_icons(self):
        for text in ('#232b33', '#f1f4f7'):
            icon = timeline_control_icon('play', text)
            pixmap = icon.pixmap(16, 16)
            ratio = pixmap.devicePixelRatioF()
            interior = pixmap.toImage().pixelColor(int(6.5 * ratio), int(8.5 * ratio))
            self.assertEqual(interior.alpha(), 255)
            self.assertEqual(interior.name(), text)
            self.assertNotEqual(timeline_control_icon('first', text).pixmap(16, 16).toImage(),
                                timeline_control_icon('previous', text).pixmap(16, 16).toImage())

    def test_track_changes_after_marker_without_depending_on_theme(self):
        from UI.main.theme import DARK, LIGHT, theme_palette

        timeline = TimelineList()
        self.addCleanup(timeline.close)
        timeline.resize(250, 36)
        timeline.setIconSize(QtCore.QSize(17, 17))
        timeline.setFlow(QtWidgets.QListView.LeftToRight)
        timeline.setWrapping(False)
        for title in ('Start', 'Profile', 'Extrude', 'Fillet', 'Hole', 'Pattern', 'Draft'):
            timeline.addItem(QtWidgets.QListWidgetItem(tool_icon('extrude'), title))
        timeline.show()
        self.app.processEvents()

        def sample(row):
            pixmap = timeline.viewport().grab()
            image = pixmap.toImage()
            scale = pixmap.devicePixelRatioF()
            rect = timeline.visualItemRect(timeline.item(row))
            # The track is one logical pixel tall. Include rounding on fractional displays.
            x = round((rect.center().x() + 4) * scale)
            y = int((rect.bottom() - 2) * scale)
            return tuple(image.pixel(x, i) for i in range(y - 1, y + 3))

        for colors in (LIGHT, DARK):
            with self.subTest(colors=colors['panel']):
                timeline.setPalette(theme_palette(colors))
                timeline.set_marker_row(6)
                past, future = sample(1), sample(4)
                timeline.set_marker_row(2)
                self.assertEqual(sample(1), past)
                self.assertNotEqual(sample(4), future)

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

    def test_narrow_timeline_stays_one_row_while_previewing(self):
        owner, _, _ = self.layout()
        owner.window.resize(360, 250)
        owner.window.show()
        self.app.processEvents()
        strip = owner.timeline_widget.parentWidget()
        controls = [*owner.timeline_controls[:2], owner.history_play_button,
                    *owner.timeline_controls[2:], owner.timeline_widget, owner.history_options]
        self.assertEqual([strip.layout().itemAt(index).widget() for index in range(len(controls))], controls)
        self.assertTrue(all(widget.isVisible() for widget in controls))
        self.assertLessEqual(strip.height(), 36)
        height = strip.height()
        owner.history_options.menu().popup(owner.history_options.mapToGlobal(QtCore.QPoint(0, 0)))
        self.app.processEvents()
        self.assertTrue(owner.history_speed.isVisible())
        self.assertTrue(owner.history_slider.isVisible())
        self.assertEqual(owner.history_playback_timer.interval(), 1000)
        owner.history_speed.setCurrentIndex(2)
        self.assertEqual(owner.history_playback_timer.interval(), 500)
        owner.history_options.menu().close()
        self.assertFalse(owner.history_speed.isVisible())

        graph = owner.action_manager.parametric_graph
        before = graph.to_data()
        self.assertFalse(owner.action_manager.graph_undo)
        with patch('UI.main.content.TimelinePreview') as preview:
            owner.history_slider.setValue(2)
            self.assertTrue(owner.action_manager.interaction_locked)
            self.assertEqual(owner.timeline_widget.marker_row, 2)
            self.assertEqual(strip.height(), height)
            preview.return_value.show.assert_called_with(2)
            owner.timeline_controls[-1].click()
            self.assertFalse(owner.history_preview_action.isChecked())
            self.assertIsNone(owner.timeline_preview)
            preview.return_value.close.assert_called_once()
            self.assertFalse(owner.action_manager.interaction_locked)
            self.assertEqual(owner.timeline_widget.marker_row, 3)
        self.assertEqual(graph.to_data(), before)
        self.assertFalse(owner.action_manager.graph_undo)

    def test_group_toggles_are_mouse_targets_without_moving_the_marker(self):
        owner, sketch, boundary = self.layout()
        owner.timeline_groups = [{'features': [sketch.id, boundary.id], 'name': 'Group', 'collapsed': False}]
        owner.apply_timeline_groups()
        owner.window.resize(400, 240)
        owner.window.show()
        self.app.processEvents()
        timeline = owner.timeline_widget
        header, member = timeline.item(2), timeline.item(3)
        self.assertTrue(timeline.item(0).data(START_ROLE))
        self.assertEqual(timeline.visualItemRect(timeline.item(0)).width(), 9)
        self.assertTrue(timeline.item(0).icon().isNull())
        self.assertEqual(header.data(GROUP_STATUS_ROLE), 'active')
        with patch('UI.main.content.TimelinePreview') as preview:
            owner.move_history_marker(2)
            for expected in (True, False):
                self.app.processEvents()
                hit = FeatureIconDelegate.group_toggle_rect(timeline.visualItemRect(header)).center()
                QtTest.QTest.mouseClick(timeline.viewport(), QtCore.Qt.LeftButton, pos=hit)
                self.assertEqual(member.isHidden(), expected)
                self.assertEqual(timeline.marker_row, 2)
                self.assertEqual(timeline.currentItem(), header)
            preview.return_value.show.assert_called_once_with(2)

    def test_group_status_is_independent_of_history_position(self):
        owner, sketch, boundary = self.layout()
        manager = owner.action_manager
        owner.timeline_groups = [{'features': [sketch.id, boundary.id], 'name': 'Group', 'collapsed': True}]
        for ids, status in (([], 'active'), ([boundary.id], 'mixed'), ([sketch.id, boundary.id], 'suppressed')):
            manager.parametric_graph = manager.parametric_graph.with_suppression(ids, True)
            owner.refresh_timeline()
            owner.timeline_widget.set_marker_row(1)
            self.assertEqual(owner.timeline_widget.item(2).data(GROUP_STATUS_ROLE), status)

    def test_create_group_only_appears_for_contiguous_ungrouped_selection(self):
        owner, sketch, boundary = self.layout()
        widget = owner.timeline_widget
        owner.timeline_groups = []
        owner.panel_inputs = Mock()
        owner.panel_inputs.getText.return_value = 'Stock', True

        def create(menu, _position):
            action = next(action for action in menu.actions() if action.text() == 'Create Group')
            action.trigger()
            return action

        widget.item(2).setSelected(True)
        widget.item(3).setSelected(True)
        with patch.object(owner, 'execute_timeline_menu', create):
            owner.parametric_context_menu(2, QtCore.QPoint())
        self.assertEqual(owner.timeline_groups, [
            {'name': 'Stock', 'features': [sketch.id, boundary.id], 'collapsed': False}])
        self.assertFalse(owner.timeline_group_selection(boundary.id))
        owner.timeline_groups.clear()
        widget.item(2).setSelected(False)
        widget.item(1).setSelected(True)
        self.assertFalse(owner.timeline_group_selection(boundary.id))

    def test_long_timeline_wheel_and_menu_recenter_the_marker(self):
        owner, _, _ = self.layout()
        owner.window.resize(370, 240)
        owner.window.show()
        for index in range(40):
            owner.timeline_widget.addItem(QtWidgets.QListWidgetItem(tool_icon('feature'), f'Step {index}'))
        self.app.processEvents()
        timeline = owner.timeline_widget
        last = timeline.count() - 1
        timeline.item(last).setHidden(True)
        timeline.set_marker_row(last)
        bar = timeline.horizontalScrollBar()
        rail = owner.timeline_scroll_rail
        self.assertTrue(rail.isVisible())
        self.assertEqual(rail.maximum(), bar.maximum())
        self.assertLessEqual(timeline.parentWidget().height(), 36)
        selected = timeline.currentRow()
        rail.setValue(bar.maximum() // 2)
        self.assertEqual(bar.value(), rail.value())
        self.assertEqual(timeline.marker_row, last)
        self.assertEqual(timeline.currentRow(), selected)
        bar.setValue(0)
        self.assertEqual(rail.value(), 0)
        point = QtCore.QPointF(timeline.viewport().rect().center())
        event = QtGui.QWheelEvent(point, point, QtCore.QPoint(), QtCore.QPoint(0, -120),
                                  QtCore.Qt.NoButton, QtCore.Qt.NoModifier, QtCore.Qt.NoScrollPhase, False)
        self.app.sendEvent(timeline.viewport(), event)
        self.assertGreater(bar.value(), 0)
        owner.history_marker_action.trigger()
        self.assertGreaterEqual(bar.value(), bar.maximum() - 3)
        self.assertEqual(rail.value(), bar.value())
        marker = timeline.marker_item(last)
        self.assertIs(marker, timeline.item(last - 1))
        self.assertTrue(timeline.viewport().rect().contains(timeline.visualItemRect(marker).center()))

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

    def test_timeline_delete_rejects_stale_menu_and_stale_review(self):
        owner, manager, graph, boundary, suffix = self._direct_model_layout()
        document = object()
        owner.documents = type('Documents', (), {})()
        owner.documents.current = document
        review = owner.confirm_browser_deletion = Mock(return_value=True)
        actions = tuple(manager.graph_undo)
        index = graph.features.index(boundary)

        def select(menu, _position):
            return next(action for action in menu.actions() if action.text() == 'Delete')

        def select_stale(menu, position):
            owner.documents.current = object()
            return select(menu, position)

        with patch.object(owner, 'execute_timeline_menu', select_stale):
            owner.parametric_context_menu(index, QtCore.QPoint())
        review.assert_not_called()
        self.assertIs(manager.parametric_graph, graph)
        owner.documents.current = document

        def confirm(*_):
            owner.documents.current = object()
            return True

        review.side_effect = confirm
        with patch.object(owner, 'execute_timeline_menu', select):
            owner.parametric_context_menu(index, QtCore.QPoint())
        review.assert_called_once_with(boundary.name, [suffix.name], 'These dependent steps will also be deleted.')
        owner.report_status.assert_called_with('The model changed. Review Delete again.')
        self.assertIs(manager.parametric_graph, graph)
        self.assertEqual(tuple(manager.graph_undo), actions)

    def _direct_model_layout(self):
        import pyvista as pv

        owner, sketch, boundary = self.layout()
        graph = owner.action_manager.parametric_graph
        suffix = Feature.create('Positioned extrusion', 'move', {'translation': [4, 2, 0]}, boundary.id)
        graph = FeatureGraph([*graph.features, suffix])
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        owner.action_manager = manager = ActionManager(plotter)
        owner.plotter = plotter
        owner.report_status = Mock()
        manager.install_parametric_graph(graph)
        manager.timeline_callback = owner.refresh_timeline
        owner.refresh_timeline()
        owner.recovery = Mock()
        return owner, manager, graph, boundary, suffix

    def test_direct_model_command_is_confirmed_and_undoes_in_one_history_step(self):
        owner, manager, graph, boundary, suffix = self._direct_model_layout()
        before = graph.to_data()
        camera = manager.plotter.camera
        pose = camera.GetPosition(), camera.GetFocalPoint(), camera.GetViewUp()
        owner.confirm_direct_model_conversion = Mock(return_value=True)

        def choose_conversion(menu, _position):
            entries = [action for action in menu.actions() if not action.isSeparator()]
            index = next(row for row, action in enumerate(entries)
                         if action.objectName() == 'timelineConvertToDirect')
            self.assertEqual(entries[index - 1].text(), 'Roll History Marker Here')
            self.assertTrue(entries[index].isEnabled())
            return entries[index]

        with patch.object(owner, 'execute_timeline_menu', choose_conversion):
            owner.parametric_context_menu(2, QtCore.QPoint())
        owner.recovery.capture.assert_called_once_with()
        self.assertEqual([(item.id, item.kind) for item in manager.parametric_graph.features],
                         [(boundary.id, 'frozen_body'), (suffix.id, 'move')])
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual((camera.GetPosition(), camera.GetFocalPoint(), camera.GetViewUp()), pose)
        self.assertEqual(owner.timeline_widget.currentItem().data(QtCore.Qt.UserRole), boundary.id)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), before)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.features[0].kind, 'frozen_body')

    def test_cancelled_conversion_keeps_graph_undo_and_recovery_unchanged(self):
        owner, manager, graph, boundary, _ = self._direct_model_layout()
        owner.confirm_direct_model_conversion = Mock(return_value=False)
        self.assertFalse(owner.convert_timeline_prefix(graph, boundary.id))
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        owner.recovery.capture.assert_not_called()
        owner.confirm_direct_model_conversion.assert_called_once()
        owner.timeline_preview = object()
        self.assertFalse(owner.convert_timeline_prefix(graph, boundary.id))
        self.assertEqual(owner.confirm_direct_model_conversion.call_count, 1)

    def test_reveal_profiled_step_expands_a_group_without_moving_history_marker(self):
        owner, sketch, boundary = self.layout()
        owner.timeline_groups = [{'features': [sketch.id, boundary.id], 'name': 'Group', 'collapsed': True}]
        owner.apply_timeline_groups()
        owner.timeline_widget.set_marker_row(3)
        self.assertTrue(owner.timeline_widget.item(3).isHidden())
        self.assertTrue(owner.reveal_timeline_feature(boundary.id))
        self.assertEqual(owner.timeline_widget.currentItem().data(QtCore.Qt.UserRole), boundary.id)
        self.assertFalse(owner.timeline_widget.item(3).isHidden())
        self.assertEqual(owner.timeline_widget.marker_row, 3)

    def test_create_body_feature_finds_its_exact_browser_identity_not_a_prefix(self):
        owner, _, extrusion = self.layout()
        owner.model_browser = SimpleNamespace(object_rows={('body', 0): object(), ('body', 1): object()})
        graph = SimpleNamespace(latest_solid_id='later', body_names={
            'later': (f'body:{extrusion.id}other', f'body:{extrusion.id}'),
        })
        self.assertEqual(owner.timeline_browser_key(extrusion, graph), ('body', 1))

    def test_context_menu_places_edit_rename_and_marker_in_reference_order(self):
        owner, sketch, _ = self.layout()
        order, advanced = [], []

        def choose_profile(menu, _position):
            order.extend(action.text() for action in menu.actions() if not action.isSeparator())
            more = next(action.menu() for action in menu.actions() if action.text() == 'More Timeline Actions')
            advanced.extend(action.text() for action in more.actions())
            return next(action for action in menu.actions() if action.text() == 'Edit Profile Sketch')

        owner.edit_project_sketch = Mock()
        with (patch.object(owner, 'execute_timeline_menu', choose_profile),
              patch.object(owner, 'can_edit_feature', return_value=True),
              patch.object(QtWidgets.QMessageBox, 'warning') as warning):
            owner.parametric_context_menu(2, QtCore.QPoint())
            self.assertFalse(warning.called, warning.call_args)
        self.assertEqual(order[:5], ['Edit Feature', 'Edit Profile Sketch', 'Rename', 'Delete', 'Roll History Marker Here'])
        self.assertEqual(order.count('Edit Feature'), 1)
        self.assertIn('Edit Feature Settings…', advanced)
        owner.edit_project_sketch.assert_called_once_with(sketch)


if __name__ == '__main__':
    unittest.main()
