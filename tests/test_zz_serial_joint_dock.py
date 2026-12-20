"""Hosted authoring and atomic preview/capture for dependent assembly motion."""

import unittest
from unittest.mock import Mock, patch

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.assembly_animation import animate_assembly
from UI.main.content import LayoutManager
from UI.main.linked_joint_animation import animate_linked_joint
from UI.main.revolute_animation import animate_revolute_joint
from UI.main.rigid_joint_dialog import RigidJointDialog
from UI.model.ActionManager import ActionManager
from UI.model.assembly_pose_preset import POSE_PRESET_KIND, save_assembly_pose
from UI.model.serial_joint import SERIAL_PARENT
from UI.model.rigid_joint import drive_revolute_joint
from test_parts_list import host_viewport_forms
from test_sketch_scene_constraints import dispose_viewport_test_widget
from test_zz_assembly_motion import poses
from test_zz_serial_joints import native_chain


class SerialDockTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        _, cls.graph, cls.steps, cls.link, cls.origins = native_chain(add_link=True)

    def viewport(self, graph):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        plotter = owner.plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        self.addCleanup(self.release, owner)
        host_viewport_forms(owner)
        manager = owner.action_manager = ActionManager(plotter)
        manager.document_units = 'cm'
        owner.documents = Mock()
        owner.report_status = Mock()
        owner.update_tool_state = Mock()
        manager.install_parametric_graph(graph, reset_history=True)
        plotter.show(auto_close=False)
        return owner, manager

    @staticmethod
    def release(owner):
        owner.window.close()
        dispose_viewport_test_widget(owner.window)
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)

    def run_in_panel(self, owner, action, callback):
        errors = []
        seen = []

        def interact():
            dialog = owner.panel_inputs.active_dialog
            try:
                self.assertIsNotNone(dialog)
                self.assertFalse(dialog.isWindow())
                self.assertGreater(owner.operation_panel.y(), owner.navigation_cube.geometry().bottom())
                seen.append(dialog.objectName())
                callback(dialog)
            except BaseException as error:
                errors.append(error)
                if dialog is not None:
                    dialog.reject()

        QtCore.QTimer.singleShot(0, interact)
        value = action()
        if errors:
            raise errors[0]
        self.assertEqual(len(seen), 1)
        return value

    def test_explicit_follow_selection_hosts_preview_without_modifying_model_until_apply(self):
        parent, child, _ = self.steps
        graph = self.graph.before(child.id)
        owner, manager = self.viewport(graph)

        def author(commit):
            def check(dialog):
                self.assertIsInstance(dialog, RigidJointDialog)
                self.assertEqual(dialog.objectName(), 'rigidJointDialog')
                self.assertFalse(dialog.follow_support.isChecked())
                dialog.moving.setCurrentIndex(dialog.moving.findData(self.origins[3]))
                dialog.stationary.setCurrentIndex(dialog.stationary.findData(self.origins[2]))
                self.assertFalse(dialog.confirm.isEnabled())
                dialog.follow_support.click()
                self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
                self.assertEqual(dialog.preview_feature.parameters[SERIAL_PARENT], parent.id)
                dialog.preview.click()
                actor = owner.plotter.actors['rigid_joint_adjustment_preview']
                self.assertFalse(actor.GetPickable())
                self.assertFalse(actor.GetUseBounds())
                self.assertIs(manager.parametric_graph, graph)
                if commit:
                    dialog.confirm.click()
                else:
                    dialog.buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
            return check

        self.assertFalse(self.run_in_panel(owner, owner.create_slider_joint, author(False)))
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        self.assertNotIn('rigid_joint_adjustment_preview', owner.plotter.actors)
        self.assertTrue(self.run_in_panel(owner, owner.create_slider_joint, author(True)))
        self.assertEqual(manager.parametric_graph.features[-1].parameters[SERIAL_PARENT], parent.id)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_play_pause_revert_and_manual_capture_in_one_undo_match_preview(self):
        owner, manager = self.viewport(self.graph)
        old = manager.current_part

        def drive(dialog, *, commit):
            timer = dialog.playback.timer
            self.assertEqual(dialog.objectName(), 'assemblyAnimationDialog')
            self.assertEqual(dialog.playback.drivers, (0, None))
            self.assertFalse(dialog.coordinates[1].isEnabled())
            self.assertIn('°', dialog.coordinates[0].suffix())
            simulated = [20.]
            dialog.playback.clock = lambda: simulated[0]
            self.assertTrue(dialog.play())
            simulated[0] += .9
            timer.timeout.emit()
            self.assertTrue(dialog.pause())
            self.assertFalse(timer.isActive())
            self.assertTrue(dialog.capture_button.isEnabled())
            self.assertIs(manager.current_part, old)
            during = dialog.playback.preview.actors.copy()
            self.assertTrue(dialog.play())
            simulated[0] += .4
            timer.timeout.emit()
            self.assertTrue(dialog.pause())
            self.assertEqual(set(during), set(dialog.playback.preview.actors))
            self.assertTrue(all(during[name] is dialog.playback.preview.actors[name] for name in during))
            dialog.coordinates[0].setValue(48.)
            self.assertTrue(dialog.preview_pose())
            self.assertFalse(timer.isActive())
            angle, slide = dialog.playback.last_pose[0]
            self.assertAlmostEqual(angle, 48.)
            self.assertAlmostEqual(slide, 5.)
            self.assertIs(manager.current_part, old)
            for actor in dialog.playback.preview.actors.values():
                self.assertFalse(actor.GetPickable())
            if commit:
                self.assertTrue(dialog.capture())
            else:
                dialog.stop_button.click()
                self.assertTrue(owner.plotter.actors['main_part'].GetVisibility())
                self.assertFalse(dialog.capture_button.isEnabled())
                self.assertIs(manager.current_part, old)
                dialog.reject()

        action = lambda: animate_assembly(owner, focus_joint=self.steps[0].id)
        self.assertTrue(self.run_in_panel(owner, action, lambda dlg: drive(dlg, commit=False)))
        self.assertIs(manager.current_part, old)
        self.assertFalse(manager.graph_undo)
        self.assertTrue(self.run_in_panel(owner, action, lambda dlg: drive(dlg, commit=True)))
        np.testing.assert_allclose(poses(manager.parametric_graph, self.steps), (48., 5., -27.))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertFalse(any(name.startswith('fluent_assembly_playback_') for name in owner.plotter.actors))
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), self.graph.to_data())

    def test_saved_position_panel_is_read_only_until_apply_and_reverts_preview(self):
        saved, identity = save_assembly_pose(self.graph, 'Home position')
        moved = drive_revolute_joint(saved, self.steps[-1].id, 46.)
        owner, manager = self.viewport(moved)
        original = owner.plotter.actors['main_part']

        def inspect(commit):
            def check(dialog):
                self.assertEqual(dialog.objectName(), 'assemblyPosePresets')
                self.assertEqual(dialog.presets.currentData(), identity)
                self.assertFalse(dialog.apply_button.isEnabled())
                self.assertTrue(dialog.preview_preset(), dialog.status.text())
                self.assertFalse(original.GetVisibility())
                self.assertTrue(manager.interaction_locked)
                self.assertIn('°', dialog.summary.text())
                self.assertIs(manager.parametric_graph, moved)
                for actor in dialog.preview.actors.values():
                    self.assertFalse(actor.GetPickable())
                if commit:
                    dialog.apply_button.click()
                else:
                    dialog.reject()
            return check

        call = lambda: owner.open_position_presets(identity)
        self.assertFalse(self.run_in_panel(owner, call, inspect(False)))
        self.assertIs(manager.parametric_graph, moved)
        self.assertTrue(original.GetVisibility())
        self.assertTrue(self.run_in_panel(owner, call, inspect(True)))
        self.assertFalse(manager.interaction_locked)
        np.testing.assert_allclose(poses(manager.parametric_graph, self.steps), (24., 2.5, -27.))
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), moved.to_data())

    def test_named_preset_records_current_geometry_without_replacing_main_shape(self):
        owner, manager = self.viewport(self.graph)
        shape = manager.current_part

        def save(dialog):
            self.assertFalse(dialog.save_button.isEnabled())
            dialog.name.setText('Fixture position')
            self.assertTrue(dialog.save_button.isEnabled())
            dialog.save_button.click()

        self.assertTrue(self.run_in_panel(owner, owner.open_position_presets, save))
        self.assertIs(manager.current_part, shape)
        preset, = manager.parametric_graph.steps_of_kind(POSE_PRESET_KIND)
        self.assertEqual(preset.name, 'Fixture position')
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), self.graph.to_data())

    def test_serial_shortcuts_open_model_preview_focused_on_requested_driver(self):
        owner, _ = self.viewport(self.graph)
        with patch('UI.main.assembly_animation.animate_assembly', return_value=True) as show:
            self.assertTrue(animate_revolute_joint(owner, self.steps[0].id))
            show.assert_called_once_with(owner, focus_joint=self.steps[0].id)
            show.reset_mock()
            self.assertTrue(animate_linked_joint(owner, self.link.id))
            show.assert_called_once_with(owner, focus_link=self.link.id)
