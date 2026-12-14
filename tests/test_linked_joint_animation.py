"""Review the paired native motion without editing the saved assembly."""

from dataclasses import replace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from test_motion_link import assembly, link_for
from UI.main.content import LayoutManager
from UI.main.linked_joint_animation import LinkedJointAnimationDialog, LinkedJointPlayback
from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import FeatureGraph
from UI.model.linked_joint_animation import LinkedJointMotion
from UI.model.rigid_joint import REVOLUTE_DRIVE_ANGLE, SLIDER_DRIVE_DISTANCE, drive_revolute_joint


class LinkedJointAnimationTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        pair, self.hinge, self.slide, *_ = assembly()
        self.graph, self.record = link_for(pair, self.hinge, self.slide)
        self.plan = LinkedJointMotion(self.graph, self.record.id)

    def test_reverse_motion_intersects_both_limits_in_driver_units(self):
        self.assertEqual(self.plan.groups, ((1, 2), (4, 5)))
        self.assertEqual(self.plan.initial, (15., 2.))
        angle, travel = self.plan.axis('angle'), self.plan.axis('travel')
        self.assertEqual((angle.minimum, angle.maximum), (-75., 165.))
        self.assertEqual((travel.minimum, travel.maximum), (-3., 5.))
        for driver in ('angle', 'travel'):
            self.assertEqual(self.plan.pose_at(0., driver), (15., 2.))
            for frame in range(160):
                degrees, mm = self.plan.pose_at(frame * .137, driver)
                self.assertGreaterEqual(degrees, -75. - 1.e-10)
                self.assertLessEqual(degrees, 165. + 1.e-10)
                self.assertGreaterEqual(mm, -3. - 1.e-10)
                self.assertLessEqual(mm, 5. + 1.e-10)
                self.assertAlmostEqual(mm, 2. - (degrees - 15.) / 30., places=10)

    def test_two_world_transforms_match_real_native_drive_in_tilted_assembly(self):
        saved = self.graph.to_data()
        before = self.graph.latest_solid.solids()
        for degrees in (-62., 15., 72., 120.):
            driven = drive_revolute_joint(self.graph, self.hinge.id, degrees)
            actual = tuple(driven.feature_step(step.id).parameters[key] for step, key in (
                (self.hinge, REVOLUTE_DRIVE_ANGLE), (self.slide, SLIDER_DRIVE_DISTANCE)))
            movements = self.plan.relative_locations(actual)
            for slots, location in zip(self.plan.groups, movements, strict=True):
                for index in slots:
                    old = before[index]
                    expected = driven.latest_solid.solids()[index]
                    candidate = old.moved(location)
                    self.assertLess((candidate.center() - expected.center()).length, 1.e-7)
                    self.assertAlmostEqual(candidate.volume, expected.volume, places=7)
            for index in (0, 3, 6):
                self.assertTrue(before[index].is_same(driven.latest_solid.solids()[index]))
        self.assertEqual(self.graph.to_data(), saved)

    def test_single_value_range_and_impossible_preview_pose_are_rejected(self):
        for pose in ((15., 3.), (240., -5.5), (float('nan'), 2.)):
            with self.assertRaisesRegex(ValueError, 'shared Motion Link range'):
                self.plan.relative_locations(pose)
        fixed = drive_revolute_joint(self.graph, self.hinge.id, 15., limits={'minimum': 15., 'maximum': 15.})
        with self.assertRaisesRegex(ValueError, 'no shared motion range'):
            LinkedJointMotion(fixed, self.record.id)
        muted = FeatureGraph([replace(step, suppressed=True) if step.id == self.record.id else step
                              for step in self.graph.features], previous=self.graph)
        with self.assertRaisesRegex(ValueError, 'active solved Motion Link'):
            LinkedJointMotion(muted, self.record.id)

    def scene(self):
        plot = pv.Plotter(off_screen=True)
        self.addCleanup(plot.close)
        manager = ActionManager(plot)
        manager.install_parametric_graph(self.graph, reset_history=True)
        return plot, manager

    def test_native_preview_reuses_three_display_actors_and_restores_scene(self):
        scene, manager = self.scene()
        source = scene.actors['main_part']
        clip = scene.camera.GetClippingRange()
        before = manager.current_part
        saved = self.graph.to_data()
        manager.project_selection.select([('body', 2)])
        selected = manager.project_selection.outlines
        clock = [4.]
        playback = LinkedJointPlayback(manager, self.graph, self.record.id, clock=lambda: clock[0])
        self.addCleanup(playback.stop)
        playback.driver = 'travel'
        poses = []
        playback.pose_changed.connect(lambda angle, distance: poses.append((angle, distance)))
        with patch.object(FeatureGraph, '_build', side_effect=AssertionError('preview replayed the graph')):
            self.assertTrue(playback.play())
            self.assertFalse(source.GetVisibility())
            actors = playback.preview.actors.copy()
            self.assertEqual(set(actors), {'revolute', 'slider', 'stationary'})
            meshes = {name: actor.GetMapper().GetInput() for name, actor in actors.items()}
            clock[0] += .72
            playback.timer.timeout.emit()
            self.assertNotEqual(poses[-1], playback.plan.initial)
            for name, actor in actors.items():
                self.assertIs(actor, playback.preview.actors[name])
                self.assertIs(meshes[name], actor.GetMapper().GetInput())
                self.assertFalse(actor.GetPickable())
        driven = drive_revolute_joint(self.graph, self.hinge.id, poses[-1][0])
        for key, indices in (('revolute', (1, 2)), ('slider', (4, 5)), ('stationary', (0, 3, 6))):
            for index in indices:
                center = tuple(before.solids()[index].center())
                observed = actors[key].GetMatrix().MultiplyPoint((*center, 1.))[:3]
                expected = tuple(driven.latest_solid.solids()[index].center())
                np.testing.assert_allclose(observed, expected, atol=1.e-7)
        playback.stop()
        self.assertTrue(source.GetVisibility())
        self.assertEqual(scene.camera.GetClippingRange(), clip)
        self.assertFalse(manager.interaction_locked)
        self.assertIs(before, manager.current_part)
        self.assertEqual(manager.project_selection.outlines, selected)
        self.assertEqual(self.graph.to_data(), saved)
        self.assertFalse(manager.graph_undo or manager.graph_redo)
        self.assertFalse(any(name.startswith('fluent_linked_joint_playback_') for name in scene.actors))

    def test_preview_removes_old_actors_when_the_model_changes(self):
        scene, manager = self.scene()
        driven = drive_revolute_joint(self.graph, self.hinge.id, 59.)
        playback = LinkedJointPlayback(manager, self.graph, self.record.id)
        self.addCleanup(playback.stop)
        self.assertTrue(playback.play())
        manager.install_parametric_graph(driven, preserve_camera=True)
        playback.timer.timeout.emit()
        self.assertFalse(playback.timer.isActive())
        self.assertTrue(scene.actors['main_part'].GetVisibility())
        self.assertFalse(any(name.startswith('fluent_linked_joint_playback_') for name in scene.actors))
        self.assertIs(manager.parametric_graph, driven)
        self.assertIs(manager.current_part, driven.latest_solid)

    def test_browser_action_opens_live_preview_then_cleans_up_on_close(self):
        scene, manager = self.scene()
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.action_manager = manager
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        owner.model_browser = ModelBrowser()
        owner.window.setCentralWidget(owner.model_browser)
        owner.model_browser.refresh(manager)
        owner.model_browser.object_command_requested.connect(owner.run_browser_object_command)
        manager.document_units = 'in'
        key = ('motion_link', self.record.id)
        menu = owner.model_browser._object_menu(owner.model_browser.object_rows[key])
        action = next(item for item in menu.actions() if item.text() == 'Animate Linked Joints…')
        self.assertTrue(action.isEnabled())
        observed = []
        timer = QtCore.QTimer(singleShot=True, interval=0)
        original_exec = LinkedJointAnimationDialog.exec

        def inspect(dialog):
            frames = []
            dialog.playback.pose_changed.connect(lambda angle, distance: frames.append((angle, distance)))
            QtTest.QTest.qWait(120)
            observed.append((dialog.driver.count(), 'in' in dialog.pose.text(), len(frames)))
            dialog.reject()

        def expect_dialog(dialog):
            timer.timeout.connect(lambda: inspect(dialog))
            timer.start()
            return original_exec(dialog)

        try:
            with patch.object(LinkedJointAnimationDialog, 'exec', expect_dialog):
                action.trigger()
        finally:
            timer.stop()
        self.assertEqual(len(observed), 1)
        self.assertEqual(observed[0][:2], (2, True))
        self.assertGreater(observed[0][2], 0)
        self.assertTrue(scene.actors['main_part'].GetVisibility())
        self.assertFalse(manager.interaction_locked)

    def test_timeline_exposes_linked_command_without_replacing_isolated_command(self):
        _, manager = self.scene()
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        owner.action_manager = manager
        owner.timeline_widget = QtWidgets.QListWidget(owner.window)
        owner.timeline_groups = []
        owner.timeline_browser_key = Mock(return_value=None)
        owner.animate_linked_joint = Mock()
        for item in self.graph.features:
            row = QtWidgets.QListWidgetItem(item.name, owner.timeline_widget)
            row.setData(QtCore.Qt.UserRole, item.id)
        owner.execute_timeline_menu = lambda menu, _: next(a for a in menu.actions()
                                                          if a.objectName() == 'timelineAnimateLinkedJoints')
        owner.parametric_context_menu(len(self.graph.features) - 1, QtCore.QPoint())
        owner.animate_linked_joint.assert_called_once_with(self.record.id)
        menu = QtWidgets.QMenu()
        action = owner.timeline_animate_joint_action(menu, self.hinge, self.graph)
        self.assertEqual(action.objectName(), 'timelineAnimateJoint')
