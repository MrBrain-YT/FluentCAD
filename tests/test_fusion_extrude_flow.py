"""Regression coverage for command-first extrusion in the Design workspace."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import build123d as cad

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtWidgets
from UI.main.content import LayoutManager
from UI.main.extrude_dialog import ExtrudeDialog
from UI.model.ActionManager import ActionManager


class FusionExtrudeFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def layout(self):
        layout = LayoutManager.__new__(LayoutManager)
        layout.window = QtWidgets.QMainWindow()
        self.addCleanup(layout.window.close)
        layout.action_manager = ActionManager(Mock(actors={}))
        layout.show_scene_operation = Mock()
        layout.disable_active_tool = Mock()
        layout.leave_sketch_workspace = Mock()
        return layout

    def open(self, layout):
        layout.open_extrude_command()
        dialog, title = layout.show_scene_operation.call_args.args
        self.assertEqual(title, 'Extrude')
        self.addCleanup(dialog.close)
        return dialog

    def test_command_opens_empty_panel_then_multiselects_profiles(self):
        layout = self.layout()
        manager = layout.action_manager
        manager.profiles = [
            {'name': f'p{index}', 'face': cad.Pos(index * 5, 0, 0) * cad.Face.make_rect(2, 2)}
            for index in range(2)
        ]

        def pick(toggle, occlude_with_solid):
            self.assertTrue(toggle)
            self.assertTrue(occlude_with_solid)
            manager.selected_profile_indices.append(len(manager.selected_profile_indices))
            manager._refresh_profile_selection()
            return True

        manager._select_profile = Mock(side_effect=pick)
        with patch('UI.main.extrude_dialog.ExtrudeHandle') as handle:
            dialog = self.open(layout)
            ok = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.assertFalse(ok.isEnabled())
            self.assertIn('profile', dialog.message.text())
            self.assertIsNone(manager.profile_selection_callback)
            handle.assert_not_called()

            dialog.scene_click()
            dialog.flush_preview()
            self.assertEqual(dialog.indices, (0,))
            self.assertEqual(dialog.distance.value(), 0.)
            self.assertFalse(ok.isEnabled())
            dialog.distance.setValue(10.)
            dialog.flush_preview()
            self.assertTrue(ok.isEnabled())
            handle.assert_called_once_with(dialog)

            dialog.scene_click()
            dialog.flush_preview()
            self.assertEqual(dialog.indices, (0, 1))
            self.assertTrue(ok.isEnabled())
            self.assertAlmostEqual(dialog.result_shape.volume, 80.)

    def test_enter_extrude_while_editing_finishes_sketch_first(self):
        layout = self.layout()
        manager = layout.action_manager
        manager.sketch_editing = True

        def finish():
            manager.sketch_editing = False
            manager.profiles = [{'name': 'rectangle', 'face': cad.Face.make_rect(2, 2)}]

        manager.exit_sketch_mode = Mock(side_effect=finish)
        dialog = self.open(layout)
        layout.disable_active_tool.assert_called_once_with()
        manager.exit_sketch_mode.assert_called_once_with()
        layout.leave_sketch_workspace.assert_called_once_with()
        self.assertFalse(manager.sketch_editing)
        self.assertEqual(dialog.indices, ())

    def test_face_can_be_picked_after_opening_and_again_after_clearing(self):
        layout = self.layout()
        manager = layout.action_manager
        manager.current_part = cad.Box(1, 1, 1)
        manager._get_face_under_mouse = Mock(return_value=(0, None))
        with patch('UI.main.extrude_dialog.ExtrudeHandle'):
            dialog = self.open(layout)
            dialog.scene_click()
            dialog.flush_preview()
            self.assertTrue(manager.profiles[0]['temporary'])
            self.assertEqual(dialog.indices, (0,))
            self.assertEqual(dialog.profile_count.text(), '1 selected')
            dialog.clear_profile_fields()
            self.assertFalse(manager.profiles)
            dialog.scene_click()
            self.assertEqual(dialog.indices, (0,))

    def test_timeline_sketch_selects_all_closed_profiles_in_an_open_command(self):
        from UI.model.feature_graph import Feature, FeatureGraph

        layout = self.layout()
        manager = layout.action_manager
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {'entities': [
            {'type': 'circle', 'center': [-2, 0], 'radius': 1},
            {'type': 'circle', 'center': [2, 0], 'radius': 1},
        ]}, plane.id)
        manager.parametric_graph = FeatureGraph([plane, sketch])
        profiles = manager.parametric_graph.results[sketch.id].profiles

        def show(identity, append):
            self.assertEqual(identity, sketch.id)
            self.assertTrue(append)
            manager.profiles = [{'name': f'p{i}', 'face': face, 'sketch_id': sketch.id, 'profile_index': i}
                                for i, face in enumerate(profiles)]

        manager.show_parametric_profiles = Mock(side_effect=show)
        with patch('UI.main.extrude_dialog.ExtrudeHandle'):
            dialog = self.open(layout)
            layout.active_operation_dialog = dialog
            item = QtWidgets.QListWidgetItem('Sketch')
            item.setData(QtCore.Qt.UserRole, sketch.id)
            layout.pick_extrusion_timeline_sketch(item)
            self.assertEqual(dialog.distance.value(), 0.)
            dialog.distance.setValue(10.)
            dialog.flush_preview()
            self.assertEqual(dialog.indices, (0, 1))
            self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())

    def test_symmetric_measurement_selects_distance_per_side_or_total_and_survives_reload(self):
        from tempfile import TemporaryDirectory
        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.snapshot import load_snapshot, save_snapshot

        layout = self.layout()
        manager = layout.action_manager
        plane = Feature.create('XY', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {'entities': [
            {'type': 'circle', 'center': [0, 0], 'radius': 1},
        ]}, plane.id)
        manager.parametric_graph = FeatureGraph([plane, sketch], {'length': 6})
        manager.profiles = [{'name': 'p', 'face': manager.parametric_graph.results[sketch.id].profiles[0],
                             'sketch_id': sketch.id, 'profile_index': 0}]
        manager.selected_profile_indices = [0]
        manager._refresh_profile_selection()
        with patch('UI.main.extrude_dialog.ExtrudeHandle'):
            dialog = self.open(layout)
            dialog.direction.setCurrentIndex(dialog.direction.findData('symmetric'))
            dialog.distance.load_parameter('length', manager.parametric_graph.values_for())
            dialog.flush_preview()
            self.assertIsNotNone(dialog.result_shape, dialog.message.text())
            self.assertAlmostEqual(dialog.result_shape.bounding_box().size.Z, 12.)
            self.assertTrue(dialog.form.isRowVisible(dialog.measurement))
            dialog.measurement.setCurrentIndex(dialog.measurement.findData('whole'))
            dialog.flush_preview()
            self.assertAlmostEqual(dialog.result_shape.bounding_box().size.Z, 6.)
            feature = manager.extrusion_feature(*dialog.extrusion_arguments(), **dialog.feature_options())
            graph = FeatureGraph([plane, sketch, feature], {'length': 6})
            self.assertEqual(feature.parameters['distance'], 'length')
            self.assertEqual(feature.parameters['distance_measurement'], 'whole')
            self.assertAlmostEqual(graph.latest_solid.bounding_box().size.Z, 6.)
            with TemporaryDirectory() as directory:
                path = Path(directory) / 'whole.fcad'
                save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
                loaded_graph = load_snapshot(path, include_feature_graph=True)[-1]
                self.assertEqual(loaded_graph.features[-1].parameters['distance_measurement'], 'whole')
                self.assertAlmostEqual(loaded_graph.latest_solid.bounding_box().size.Z, 6.)

    def test_side_groups_and_inline_profile_picker_return_to_profile_mode(self):
        layout = self.layout()
        manager = layout.action_manager
        manager.profiles = [{'name': 'p', 'face': cad.Face.make_rect(2, 2)}]
        manager.selected_profile_indices = [0]
        manager._refresh_profile_selection()
        with patch('UI.main.extrude_dialog.ExtrudeHandle'):
            dialog = self.open(layout)
            self.assertTrue(dialog.profile_input.clear_button.isEnabled())
            self.assertFalse(dialog.form.isRowVisible(dialog.second_heading))
            dialog.direction.setCurrentIndex(dialog.direction.findData('two'))
            dialog.flush_preview()
            self.assertTrue(dialog.form.isRowVisible(dialog.primary_heading))
            self.assertTrue(dialog.form.isRowVisible(dialog.second_heading))
            self.assertFalse(dialog.form.isRowVisible(dialog.measurement))
            self.assertFalse(dialog.form.isRowVisible(dialog.offset))
            dialog.start.setCurrentIndex(dialog.start.findData('offset'))
            dialog.offset.setValue(2.)
            dialog.flush_preview()
            self.assertTrue(dialog.form.isRowVisible(dialog.offset))
            self.assertTrue(dialog.feature_options()['start_offset_mode'])
            self.assertEqual(dialog.extrusion_arguments()[3], 2.)
            dialog.start.setCurrentIndex(dialog.start.findData('profile'))
            dialog.flush_preview()
            self.assertEqual(dialog.extrusion_arguments()[3], 0.)
            self.assertFalse(dialog.form.isRowVisible(dialog.offset))
            dialog.start.setCurrentIndex(dialog.start.findData('face'))
            dialog.flush_preview()
            dialog.pick_start.click()
            self.assertEqual(dialog.pick_start.text(), 'Cancel selection')
            self.assertFalse(dialog.profile_count.property('operationPicking'))
            dialog.profile_count.click()
            self.assertFalse(dialog.picking_geometry)
            self.assertEqual(dialog.pick_start.text(), 'Select in scene')
            self.assertTrue(dialog.profile_count.property('operationPicking'))
            dialog.profile_input.clear_button.click()
            self.assertFalse(dialog.profile_input.clear_button.isEnabled())
            self.assertEqual(dialog.indices, ())

    def test_design_shortcuts_share_ribbon_commands_and_canvas_context(self):
        layout = self.layout()
        layout.plotter = QtWidgets.QWidget(layout.window)
        layout.settings = Mock()
        layout.settings.value.side_effect = lambda name, default, **kwargs: default
        layout.shortcuts = []
        layout.shortcut_registry = {}
        menu = QtWidgets.QMenu(layout.window)
        layout.command_actions = {key: menu.addAction(key) for key in ('extrude', 'hole', 'press_pull', 'inspect', 'fit')}
        execute = Mock()
        layout.command_actions['extrude'].triggered.connect(execute)
        layout.register_design_shortcuts()
        keyboard, default = layout.shortcut_registry['Extrude']
        self.assertEqual(default, 'E')
        self.assertEqual(keyboard.context(), QtCore.Qt.WidgetWithChildrenShortcut)
        keyboard.activated.emit()
        execute.assert_called_once_with()
        layout.shortcut_registry['Freeform Selection'][0].activated.emit()
        self.assertEqual(layout.action_manager.selection_shape, 'lasso')
        layout.settings.setValue.assert_called_once_with('selection/shape', 'lasso')
        layout.shortcut_registry['Paint Selection'][0].activated.emit()
        self.assertEqual(layout.action_manager.selection_shape, 'paint')


if __name__ == '__main__':
    unittest.main()
