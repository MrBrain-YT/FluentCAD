"""End-to-end interactions between the marker, normal tools and replay."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import test_timeline_rollback_edit as fixture
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from UI.main.timeline_widget import ERROR_ROLE, WARNING_ROLE
from UI.model.feature_graph import Feature
from UI.model.history_marker import document_model
from UI.model.snapshot import load_snapshot
from test_history_replay import cut_graph
from test_smart_delete_faces import treated_box, treatments


class HistoryMarkerUiTest(unittest.TestCase):
    layout = fixture.TimelineRollbackEditTest.layout

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_insert_from_normal_ribbon_rebuilds_entire_tail_and_keeps_history(self):
        owner, base, final = self.layout()
        manager = owner.action_manager
        original = manager.parametric_graph
        owner.move_history_marker(1)
        self.assertTrue(owner.tool_tabs.isEnabled())
        action = QtGui.QAction('Scale')
        action.setProperty('commandId', 'scale')
        def change():
            prefix = manager.parametric_graph
            self.assertFalse(manager.interaction_locked)
            self.assertEqual(len(prefix.features), 1)
            self.assertEqual(owner.timeline_widget.count(), 4)
            self.assertEqual(owner.timeline_widget.marker_row, 1)
            new = Feature.create('First scale', 'scale', {'factor': 3}, base.id)
            manager.install_parametric_graph(prefix.inserting(1, [new]))
        with patch.object(owner, 'update_tool_state'):
            owner.run_ribbon_command(action, change, False)
        _, rebuilt = document_model(manager)
        self.assertEqual([x.kind for x in rebuilt.features], ['primitive', 'scale', 'datum_plane', 'scale'])
        self.assertEqual(rebuilt.features[-1].id, final.id)
        self.assertAlmostEqual(manager.current_part.volume, original.results[base.id].volume * 27)
        self.assertAlmostEqual(rebuilt.latest_solid.volume, original.latest_solid.volume * 27)
        self.assertEqual(manager.graph_undo, [original.to_data()])
        self.assertEqual(owner.timeline_widget.marker_row, 2)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(owner.timeline_widget.marker_row, 1)
        self.assertEqual(document_model(manager)[1].to_data(), original.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(owner.timeline_widget.marker_row, 2)
        owner.timeline_controls[-1].click()
        self.assertIsNone(manager.marker_edit)
        self.assertEqual(owner.timeline_widget.marker_row, 4)
        self.assertEqual(manager.parametric_graph.to_data(), rebuilt.to_data())
        self.assertAlmostEqual(manager.current_part.volume, rebuilt.latest_solid.volume)

    def test_consecutive_operations_stay_before_first_future_step_until_manual_return(self):
        owner, base, final = self.layout()
        manager = owner.action_manager
        original = manager.parametric_graph
        owner.move_history_marker(1)
        self.assertTrue(owner.edit_at_history_marker())
        for row, factor in enumerate((3, 2), 2):
            prefix = manager.parametric_graph
            scale = Feature.create('Scale before plane', 'scale', {'factor': factor}, prefix.latest_solid_id)
            manager.install_parametric_graph(prefix.inserting(row - 1, [scale]))
            self.assertEqual(owner.timeline_widget.marker_row, row)
            self.assertEqual(owner.history_slider.value(), row)
            self.assertEqual(owner.timeline_widget.count(), row + 3)
            self.assertEqual(manager.parametric_graph.latest_solid_id, scale.id)
            self.assertFalse(manager.interaction_locked)
            self.assertTrue(owner.timeline_controls[-1].isEnabled())
            complete = document_model(manager)[1]
            self.assertEqual(complete.features[row].id, original.features[1].id)
            self.assertEqual(complete.features[-1].input_id, scale.id)
            self.assertFalse(complete.replay_errors)
        self.assertAlmostEqual(manager.current_part.volume, original.results[base.id].volume * 6**3)
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'consecutive.fcad'
            owner.write_document_snapshot(path)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), complete.to_data())
        for action, expected in ((manager.undo_solid, 2), (manager.undo_solid, 1),
                                 (manager.redo_solid, 2), (manager.redo_solid, 3)):
            self.assertTrue(action())
            self.assertEqual(owner.timeline_widget.marker_row, expected)
            self.assertEqual(len(manager.parametric_graph.features), expected)
        self.assertFalse(manager.redo_solid())
        self.assertEqual(owner.timeline_widget.marker_row, 3)
        owner.timeline_controls[-1].click()
        self.assertEqual(owner.timeline_widget.marker_row, 5)
        self.assertIsNone(manager.marker_edit)
        self.assertEqual(manager.parametric_graph.latest_solid_id, final.id)
        self.assertAlmostEqual(manager.current_part.volume, original.latest_solid.volume * 6**3)
        self.assertEqual(len(manager.graph_undo), 2)

    def test_repeat_move_at_marker_then_seek_to_end(self):
        owner, base, final = self.layout()
        manager = owner.action_manager
        owner.panel_inputs = Mock()
        def move(dialog):
            dialog.offset[0].setValue(1.)
            dialog.accept()
            return dialog.result()
        owner.panel_inputs.exec_dialog.side_effect = move
        owner.move_history_marker(1)
        for row in (2, 3):
            self.assertTrue(owner.history_insert_move_action.isEnabled())
            owner.history_insert_move_action.trigger()
            self.assertEqual(owner.timeline_widget.marker_row, row)
            self.assertIsNone(owner.timeline_preview)
            self.assertEqual(manager.parametric_graph.features[-1].kind, 'move')
            self.assertTrue(owner.history_insert_sketch_menu.isEnabled())
            self.assertTrue(owner.history_insert_chamfer_action.isEnabled())
        self.assertEqual(len(manager.graph_undo), 2)
        owner.history_slider.setValue(5)
        self.assertEqual(owner.timeline_widget.marker_row, 5)
        self.assertIsNone(manager.marker_edit)
        self.assertEqual(manager.parametric_graph.latest_solid_id, final.id)
        self.assertEqual([f.kind for f in manager.parametric_graph.features],
                         ['primitive', 'move', 'move', 'datum_plane', 'scale'])

    def test_rename_at_marker_and_undo_preserve_tail(self):
        owner, base, final = self.layout()
        manager = owner.action_manager
        owner.move_history_marker(1)
        self.assertTrue(owner.edit_at_history_marker())
        manager.rename_parametric_feature(base.id, 'Stock')
        self.assertEqual(owner.timeline_widget.item(1).text(), 'Stock')
        self.assertEqual(owner.timeline_widget.marker_row, 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(owner.timeline_widget.item(1).text(), 'Box')
        self.assertEqual(owner.timeline_widget.marker_row, 1)
        self.assertEqual(document_model(manager)[1].latest_solid_id, final.id)

    def test_dragging_slider_to_last_row_releases_the_preview(self):
        owner, base, final = self.layout()
        manager = owner.action_manager
        owner.move_history_marker(1)
        self.assertTrue(owner.edit_at_history_marker())
        owner.history_slider.setSliderDown(True)
        owner.history_slider.setValue(2)
        owner.history_slider.setValue(3)
        owner.history_slider.setSliderDown(False)
        self.assertIsNone(owner.timeline_preview)
        self.assertIsNone(manager.marker_edit)
        self.assertFalse(manager.interaction_locked)
        self.assertEqual(owner.timeline_widget.marker_row, 3)
        self.assertEqual(manager.parametric_graph.latest_solid_id, final.id)

    def test_canvas_click_uses_prefix_and_escaping_or_saving_never_loses_tail(self):
        owner, _, _ = self.layout()
        manager = owner.action_manager
        owner.plotter = owner.window.centralWidget()
        original = manager.parametric_graph
        owner.move_history_marker(1)
        QtTest.QTest.mouseClick(owner.plotter, QtCore.Qt.LeftButton, pos=QtCore.QPoint(3, 5))
        self.assertFalse(manager.interaction_locked)
        self.assertIsNone(owner.timeline_preview)
        self.assertEqual(manager.parametric_graph.features, original.features[:1])
        self.assertEqual(document_model(manager), (original.latest_solid, original))
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'editing.fcad'
            owner.write_document_snapshot(path)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), original.to_data())
        owner.cancel_selection()
        self.assertIs(manager.parametric_graph, original)
        self.assertEqual(owner.timeline_widget.marker_row, 3)
        self.assertFalse(manager.graph_undo)

    def test_failed_cut_turns_red_and_undo_redo_and_reopen_keep_the_correct_error(self):
        owner, _, _ = self.layout()
        manager = owner.action_manager
        graph = cut_graph()
        manager.install_parametric_graph(graph, reset_history=True)
        owner.move_history_marker(1)
        owner.history_edit_action.trigger()
        prefix = manager.parametric_graph
        shift = Feature.create('Move stock', 'move', {'translation': [40, 0, 0]}, 'stock')
        manager.install_parametric_graph(prefix.inserting(1, [shift]))
        broken = document_model(manager)[1]
        self.assertEqual(owner.timeline_widget.marker_row, 2)
        self.assertIn('cut', broken.replay_errors)
        self.assertTrue(owner.timeline_widget.item(5).data(ERROR_ROLE))
        self.assertIn(broken.replay_errors['cut'], owner.timeline_widget.item(5).toolTip())
        self.assertTrue(owner.timeline_widget.item(6).data(WARNING_ROLE))
        self.assertFalse(owner.timeline_widget.item(4).data(ERROR_ROLE))
        self.assertTrue(manager.undo_solid())
        self.assertFalse(owner.timeline_widget.item(4).data(ERROR_ROLE))
        self.assertTrue(manager.redo_solid())
        self.assertTrue(owner.timeline_widget.item(5).data(ERROR_ROLE))
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'replay.fcad'
            owner.write_document_snapshot(path)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertIn('cut', reopened.replay_errors)
            self.assertEqual(len(reopened.features), 6)
        # A second operation at the same marker brings the stock back under
        # the bore. The downstream error must clear without jumping to the end.
        prefix = manager.parametric_graph
        repair = Feature.create('Return stock', 'move', {'translation': [-40, 0, 0]}, shift.id)
        manager.install_parametric_graph(prefix.inserting(2, [repair]))
        self.assertEqual(owner.timeline_widget.marker_row, 3)
        self.assertFalse(owner.timeline_widget.item(6).data(ERROR_ROLE))
        self.assertFalse(owner.timeline_widget.item(7).data(WARNING_ROLE))
        self.assertFalse(document_model(manager)[1].replay_errors)
        owner.step_timeline('last')
        self.assertAlmostEqual(manager.current_part.volume, graph.latest_solid.volume)

    def test_insert_before_first_operation_undo_and_continue(self):
        owner, base, final = self.layout()
        manager = owner.action_manager
        owner.move_history_marker(0)
        self.assertTrue(owner.edit_at_history_marker())
        self.assertIsNone(manager.current_part)
        for offset in (1, 2):
            prefix = manager.parametric_graph
            plane = Feature.create('Offset', 'datum_plane', {'origin': [0, 0, offset]})
            manager.install_parametric_graph(prefix.inserting(0, [plane]))
            self.assertEqual(owner.timeline_widget.marker_row, 1)
            self.assertIsNone(manager.current_part)
            self.assertEqual(document_model(manager)[1].features[1].id, base.id)
            if offset == 1:
                self.assertTrue(manager.undo_solid())
                self.assertEqual(owner.timeline_widget.marker_row, 0)
        owner.step_timeline('last')
        self.assertEqual(owner.timeline_widget.marker_row, 4)
        self.assertEqual(manager.parametric_graph.latest_solid_id, final.id)

    def test_delete_uses_the_canvas_only_and_preserves_sketch_delete(self):
        owner, _, _ = self.layout()
        owner.plotter = QtWidgets.QWidget(owner.window)
        owner.shortcut_registry = {}
        owner.settings = Mock()
        owner.settings.value.return_value = 'Delete'
        owner.register_constraint_delete_shortcut()
        shortcut = owner.shortcuts[-1]
        self.assertEqual(shortcut.context(), QtCore.Qt.WidgetShortcut)
        self.assertFalse(shortcut.autoRepeat())
        with (patch('UI.main.smart_delete.delete_selected_faces') as heal,
              patch.object(owner, 'delete_selected_sketch_item') as sketch):
            shortcut.activated.emit()
            heal.assert_called_once_with(owner)
            owner.action_manager.sketch_editing = True
            shortcut.activated.emit()
            sketch.assert_called_once_with()
            owner.action_manager.interaction_locked = True
            shortcut.activated.emit()
            self.assertEqual(heal.call_count, 1)
            self.assertEqual(sketch.call_count, 1)

    def test_face_delete_at_marker_preserves_the_later_move_and_one_undo(self):
        owner, _, _ = self.layout()
        owner.report_status = Mock()
        manager = owner.action_manager
        stock = treated_box()
        move = Feature.create('Position', 'move', {'translation': [5., 0., 0.]}, stock.latest_solid_id)
        original = stock.inserting(2, [move])
        manager.install_parametric_graph(original, reset_history=True)
        owner.move_history_marker(2)
        self.assertTrue(owner.edit_at_history_marker())
        index = next(iter(treatments(manager.current_part)))
        manager.select_scene_target(('face', index))
        self.assertTrue(owner.delete_canvas_selection(), owner.report_status.call_args)
        features = document_model(manager)[1].features
        self.assertEqual([f.kind for f in features], ['primitive', 'chamfer', 'delete_face_heal', 'move'])
        self.assertEqual(features[-1].input_id, features[-2].id)
        self.assertFalse(document_model(manager)[1].replay_errors)
        self.assertEqual(owner.timeline_widget.marker_row, 3)
        self.assertEqual(len(treatments(manager.current_part)), 3)
        self.assertEqual(manager.graph_undo, [original.to_data()])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(owner.timeline_widget.marker_row, 2)
        self.assertEqual(len(treatments(manager.current_part)), 4)

    def test_editing_sketch_at_marker_recovers_complete_history_in_draft(self):
        owner, _, _ = self.layout()
        fixture.TimelineRollbackEditTest.initialize_sketch_workspace(self, owner)
        manager = owner.action_manager
        graph = cut_graph()
        manager.install_parametric_graph(graph, reset_history=True)
        owner.move_history_marker(3)
        owner.inspect_timeline_entry(owner.timeline_widget.item(3))
        self.assertTrue(manager.sketch_editing)
        manager.history_edit_graph.edit('circle', parameters={
            'entities': [{'type': 'circle', 'center': [22., 0.], 'radius': 1.}],
        })
        draft = manager.recoverable_sketch()
        self.assertEqual([r['id'] for r in draft['graph']['features']], [f.id for f in graph.features])
        owner.finish_current_sketch()
        self.assertEqual(owner.timeline_widget.marker_row, 3)
        self.assertTrue(owner.timeline_widget.item(4).data(ERROR_ROLE))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(document_model(manager)[1].to_data(), graph.to_data())


if __name__ == '__main__':
    unittest.main()
