"""Native revolute playback: cached rendered motion, no graph changes."""

import unittest
from unittest.mock import Mock, patch

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from test_revolute_joint import fixture, with_hinge
from UI.main.content import LayoutManager
from UI.main.revolute_animation import RevoluteAnimationDialog, RevolutePlayback, playback_sweep
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import FeatureGraph
from UI.model.rigid_joint import drive_revolute_joint


def matrix_tuple(matrix):
    return tuple(matrix.GetElement(i, j) for i in range(4) for j in range(4))


def case(tilt=(29, 13, -43), angle=15, limits=None):
    base, moving, fixed, _ = fixture(tilt=tilt)
    joined, hinge = with_hinge(base, moving, fixed, angle)
    if limits is not None:
        joined = drive_revolute_joint(joined, hinge.id, angle, limits=limits)
        hinge = next(record for record in joined.features if record.id == hinge.id)
    return base, joined, hinge


class RevoluteAnimationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def scene(self, graph):
        plotter = pv.Plotter(off_screen=True, window_size=(440, 300))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph)
        return manager

    def test_sweep_includes_both_limits_and_default_is_local(self):
        _, graph, feature = case(angle=200, limits={'minimum': 180, 'maximum': 245})
        sweep = playback_sweep(feature.parameters)
        self.assertEqual((sweep.minimum, sweep.initial, sweep.maximum, sweep.unlimited), (180, 200, 245, False))
        self.assertAlmostEqual(sweep.angle_at(0), 200)
        self.assertAlmostEqual(sweep.angle_at(1), 245)
        self.assertAlmostEqual(sweep.angle_at(1 + 65 / 45), 180)
        self.assertAlmostEqual(sweep.angle_at(1 + 130 / 45), 245)
        for i in range(370):
            self.assertLessEqual(180, sweep.angle_at(0.02 * i))
            self.assertLessEqual(sweep.angle_at(0.02 * i), 245)
        _, _, feature = case(angle=-120)
        free = playback_sweep(feature.parameters)
        self.assertEqual((free.minimum, free.maximum, free.unlimited), (-150, -90, True))
        _, _, feature = case(angle=350, limits={'rest': 350})
        free = playback_sweep(feature.parameters)
        self.assertEqual((free.minimum, free.maximum, free.unlimited), (320, 360, True))

    def test_fake_clock_exact_tilted_motion_reuses_mapper_and_restores_viewport(self):
        _, graph, feature = case(angle=12, limits={'minimum': -45, 'maximum': 45})
        stored = graph.to_data()
        driven = drive_revolute_joint(graph, feature.id, 30.)
        manager = self.scene(graph)
        plotter = manager.plotter
        source = plotter.actors['main_part']
        source_mesh = source.GetMapper().GetInput()
        stationary_matrix = tuple(matrix_tuple(source.GetMatrix()))
        visibility = source.GetVisibility()
        pickable = source.GetPickable()
        camera = plotter.camera
        camera.AddObserver('ModifiedEvent', manager.refresh_camera_clipping)
        manager._adjusting_clipping = True
        camera.SetClippingRange(1.1, 650.)
        manager._adjusting_clipping = False
        original_view = (camera.GetPosition(), camera.GetFocalPoint(), camera.GetViewUp(),
                         camera.GetParallelScale(), camera.GetClippingRange())
        manager.selected_face_ids = set(manager.solid_body_face_ids(1))
        manager._highlight_selected_faces(render=False)
        highlight = manager.highlight_actor
        self.assertIsNotNone(highlight)
        timers = [100.]
        playback = RevolutePlayback(manager, graph, feature, clock=lambda: timers[0])
        self.addCleanup(playback.stop)
        signals = []
        playback.angle_changed.connect(signals.append)
        with patch.object(playback.preview, '_prepare', wraps=playback.preview._prepare) as prepare, patch.object(
                FeatureGraph, '_build', side_effect=AssertionError('playback rebuilt feature graph')) as rebuild, patch(
                'UI.model.ModelConverter.b123d_to_pro_mesh', side_effect=AssertionError('retessellation')) as mesh_convert, patch.object(
                manager, 'display_result', side_effect=AssertionError('recreated canonical viewport')) as display:
            self.assertTrue(playback.play())
            self.assertFalse(source.GetVisibility())
            self.assertFalse(highlight.GetVisibility())
            self.assertTrue(manager.interaction_locked)
            moving = playback.preview.actors['moving']
            stationary = playback.preview.actors['stationary']
            moving_mesh, stationary_mesh = moving.GetMapper().GetInput(), stationary.GetMapper().GetInput()
            self.assertFalse(moving.GetPickable())
            self.assertFalse(stationary.GetPickable())
            stationary_pose = matrix_tuple(stationary.GetMatrix())
            timers[0] = 100.4
            playback.timer.timeout.emit()
            self.assertAlmostEqual(signals[-1], 30.)
            before = graph.latest_solid.solids()[2].center()
            after = driven.latest_solid.solids()[2].center()
            rendered = moving.GetMatrix().MultiplyPoint((*tuple(before), 1.))
            np.testing.assert_allclose(rendered[:3], tuple(after), atol=1.e-8)
            for i in range(60):
                timers[0] += 0.017
                playback.timer.timeout.emit()
                self.assertIs(playback.preview.actors['moving'], moving)
                self.assertIs(moving.GetMapper().GetInput(), moving_mesh)
                self.assertIs(stationary.GetMapper().GetInput(), stationary_mesh)
                self.assertEqual(matrix_tuple(stationary.GetMatrix()), stationary_pose)
            playback.stop()
            prepare.assert_called_once()
            rebuild.assert_not_called()
            mesh_convert.assert_not_called()
            display.assert_not_called()
        self.assertFalse(playback.timer.isActive())
        self.assertFalse(manager.interaction_locked)
        self.assertIs(plotter.actors['main_part'], source)
        self.assertIs(source.GetMapper().GetInput(), source_mesh)
        self.assertEqual(source.GetVisibility(), visibility)
        self.assertEqual(source.GetPickable(), pickable)
        self.assertEqual(matrix_tuple(source.GetMatrix()), stationary_matrix)
        self.assertTrue(highlight.GetVisibility())
        self.assertEqual((camera.GetPosition(), camera.GetFocalPoint(), camera.GetViewUp(),
                          camera.GetParallelScale(), camera.GetClippingRange()), original_view)
        self.assertFalse(any(key.startswith('fluent_revolute_playback_') for key in plotter.actors))
        self.assertEqual(graph.to_data(), stored)
        self.assertIs(manager.current_part, graph.latest_solid)
        self.assertFalse(manager.graph_undo or manager.graph_redo)

    def test_one_sided_and_fixed_refuse_before_any_actor_changes(self):
        for limits, reason in [({'minimum': -60}, 'both motion limits'),
                               ({'maximum': 30}, 'both motion limits'),
                               ({'minimum': 15, 'maximum': 15}, 'fixed at one angle')]:
            _, graph, feature = case(limits=limits)
            manager = self.scene(graph)
            before = graph.to_data()
            actor = manager.plotter.actors['main_part']
            with self.assertRaisesRegex(ValueError, reason):
                RevolutePlayback(manager, graph, feature)
            self.assertTrue(actor.GetVisibility())
            self.assertEqual(before, graph.to_data())
            self.assertFalse(manager.graph_undo or manager.graph_redo)
            self.assertFalse(manager.interaction_locked)

    def test_programmatic_model_switch_tears_down_preview_and_leaves_new_view(self):
        _, graph, feature = case()
        manager = self.scene(graph)
        previous = manager.plotter.actors['main_part']
        playback = RevolutePlayback(manager, graph, feature)
        self.addCleanup(playback.stop)
        self.assertTrue(playback.play())
        new = drive_revolute_joint(graph, feature.id, -48.)
        manager.install_parametric_graph(new, preserve_camera=True)
        current = manager.plotter.actors['main_part']
        self.assertIsNot(current, previous)
        playback.timer.timeout.emit()
        self.assertFalse(playback.timer.isActive())
        self.assertFalse(manager.interaction_locked)
        self.assertTrue(current.GetVisibility())
        self.assertIs(manager.parametric_graph, new)
        self.assertFalse(any(key.startswith('fluent_revolute_playback_') for key in manager.plotter.actors))

    def test_hidden_moving_geometry_refuses_and_plotter_switch_restores_old_view(self):
        _, graph, feature = case()
        manager = self.scene(graph)
        old_plotter = manager.plotter
        source = old_plotter.actors['main_part']
        source.SetVisibility(False)
        playback = RevolutePlayback(manager, graph, feature)
        self.addCleanup(playback.stop)
        self.assertFalse(playback.play())
        self.assertFalse(source.GetVisibility())
        source.SetVisibility(True)
        self.assertTrue(playback.play())
        new_plotter = pv.Plotter(off_screen=True)
        self.addCleanup(new_plotter.close)
        clip = new_plotter.camera.GetClippingRange()
        manager.plotter = new_plotter
        playback.timer.timeout.emit()
        self.assertFalse(playback.timer.isActive())
        self.assertTrue(source.GetVisibility())
        self.assertEqual(new_plotter.camera.GetClippingRange(), clip)
        self.assertFalse(manager.interaction_locked)
        self.assertFalse(any(key.startswith('fluent_revolute_playback_') for key in old_plotter.actors))

    def test_closed_viewport_releases_timer_and_lock(self):
        _, graph, feature = case()
        manager = self.scene(graph)
        playback = RevolutePlayback(manager, graph, feature)
        self.addCleanup(playback.stop)
        self.assertTrue(playback.play())
        manager.plotter.close()
        playback.timer.timeout.emit()
        self.assertFalse(playback.timer.isActive())
        self.assertFalse(manager.interaction_locked)
        self.assertFalse(playback.preview.actors)

    def test_real_timeline_menu_routes_to_dialog_and_real_qt_timer(self):
        _, graph, feature = case()
        manager = self.scene(graph)
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        owner.action_manager = manager
        owner.timeline_widget = QtWidgets.QListWidget(owner.window)
        owner.timeline_groups = []
        for record in graph.features:
            row = QtWidgets.QListWidgetItem(record.name, owner.timeline_widget)
            row.setData(QtCore.Qt.UserRole, record.id)
        owner.timeline_browser_key = Mock(return_value=None)

        def choose_menu(menu, _position):
            action = next(action for action in menu.actions() if action.objectName() == 'timelineAnimateJoint')
            self.assertEqual(action.text(), 'Animate Joint…')
            self.assertTrue(action.isEnabled())
            return action

        owner.execute_timeline_menu = choose_menu
        invoked = []

        def inspect(dialog):
            invoked.append(dialog)
            self.assertTrue(dialog.playback.timer.isActive())
            self.assertIs(dialog.playback.timer.timerType(), QtCore.Qt.TimerType.PreciseTimer)
            ticks = []
            dialog.playback.angle_changed.connect(ticks.append)
            # Actual Qt timeouts, not an invoked property or mocked renderer.
            QtTest.QTest.qWait(100)
            self.assertGreaterEqual(len(ticks), 1)
            self.assertNotAlmostEqual(ticks[-1], dialog.playback.sweep.initial, places=3)
            dialog.stop_button.click()
            self.assertFalse(dialog.playback.timer.isActive())
            self.assertTrue(manager.plotter.actors['main_part'].GetVisibility())
            dialog.play_button.click()
            self.assertTrue(dialog.playback.timer.isActive())
            dialog.reject()
            self.assertFalse(dialog.playback.timer.isActive())
            return QtWidgets.QDialog.Rejected

        with patch.object(RevoluteAnimationDialog, 'exec', new=inspect):
            owner.parametric_context_menu(len(graph.features) - 1, QtCore.QPoint(15, 15))
        self.assertEqual(len(invoked), 1)
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.interaction_locked)
        self.assertFalse(manager.graph_undo)
