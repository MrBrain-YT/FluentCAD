"""Drive the Free Move center grip with native Qt events and real CAD history."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.extrude_dialog import TransformDialog
from UI.main.move_plane_handle import ScreenPlaneDrag, pointer_on_plane
from UI.main.parametric_operations import commit_parametric_operation
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


class Viewport(QtWidgets.QWidget):
    def __getattr__(self, name):
        return getattr(self.__dict__.get('scene'), name)

    def render(self):
        self.scene.render()

    def screen(self, point):
        renderer = self.scene.renderer
        renderer.SetWorldPoint(*map(float, point), 1.)
        renderer.WorldToDisplay()
        return np.asarray(renderer.GetDisplayPoint()[:2])

    def qt_point(self, point):
        x, y = self.screen(point) / self.devicePixelRatioF()
        return QtCore.QPoint(round(x), round(self.height() - y))

    def native_point(self, cursor):
        return np.array([cursor.x(), self.height() - cursor.y()]) * self.devicePixelRatioF()


class FreeMoveScreenGripTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def fixture(self, *, parallel=True):
        view = Viewport()
        view.resize(620, 480)
        view.setMouseTracking(True)
        ratio = view.devicePixelRatioF()
        plotter = view.scene = pv.Plotter(off_screen=True, window_size=(round(620 * ratio), round(480 * ratio)))
        self.addCleanup(plotter.close)
        self.addCleanup(view.close)
        view.show()
        self.app.processEvents()
        manager = ActionManager(view)
        block = Feature.create('Original box', 'primitive', {
            'type': 'box', 'dimensions': [85., 65., 50.], 'position': [35., 18., 7.],
        })
        graph = FeatureGraph([block])
        manager.install_parametric_graph(graph, reset_history=True)
        center = np.asarray(tuple(manager.current_part.center()))
        plotter.camera_position = [tuple(center + [105., -130., 105.]), tuple(center), (0., 0., 1.)]
        view.camera.SetParallelProjection(parallel)
        view.camera.SetParallelScale(75.)
        manager.refresh_camera_clipping()
        language = ShellLanguage(SimpleNamespace(window=view))
        language.locale = 'Russian'
        dialog = TransformDialog(manager, 'move', translate=language.text)
        self.addCleanup(dialog.close)
        dialog.scope.setCurrentIndex(dialog.scope.findData('all'))
        dialog.finish_move_drag()
        plotter.show(auto_close=False)
        return view, manager, dialog

    def start(self, view, axis, offset=(0, 0)):
        cursor = view.qt_point(axis.plane_center) + QtCore.QPoint(*offset)
        QtTest.QTest.mousePress(view, QtCore.Qt.LeftButton, pos=cursor)
        self.assertEqual(axis.hit_filter.active, 'screen')
        self.assertIsNotNone(axis.screen_drag)
        return cursor

    def test_perspective_free_move_preserves_rotation_pivot_and_history(self):
        view, manager, dialog = self.fixture(parallel=False)
        shape = manager.current_part
        original_graph = manager.parametric_graph.to_data()
        center = np.asarray(tuple(shape.center()))
        axis, rotation = dialog.handle.handles
        dialog.controls['dX'].setValue(2.)
        dialog.controls['rZ'].setValue(21.)
        dialog._set_move_pivot(tuple(center + [4., 1., -2.]))
        dialog.finish_move_drag()
        initial, angles, pivot, _ = dialog._move_values()
        np.testing.assert_array_equal(angles, [0., 0., 21.])
        start = self.start(view, axis, offset=(2, -2))
        end = start + QtCore.QPoint(41, 28)
        start_center = axis.plane_center.copy()
        normal = np.asarray(view.camera.GetDirectionOfProjection())
        intersection = lambda p: pointer_on_plane(view.renderer, view.native_point(p), start_center, normal)
        expected = intersection(end) - intersection(start)
        self.assertTrue(np.all(np.abs(expected) > .5))
        with patch.object(dialog, 'request_preview', wraps=dialog.request_preview) as request:
            QtTest.QTest.mouseMove(view, end)
            request.assert_called_once_with()
            QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=end)
            request.assert_called_once_with()  # Identical release does not emit a second transform.
        self.assertIsNone(axis.hit_filter.active)
        self.assertIsNone(axis.screen_drag)
        self.assertIsNone(rotation.hit_filter.active)
        translation, actual_angles, actual_pivot, _ = dialog._move_values()
        delta = np.asarray(translation) - np.asarray(initial)
        np.testing.assert_allclose(delta, expected, rtol=0., atol=1e-8)
        self.assertAlmostEqual(float(np.dot(normal, delta)), 0., places=9)
        self.assertEqual(actual_angles, angles)
        self.assertEqual(actual_pivot, pivot)
        self.assertTrue(any(dialog._move_offset_residual))
        np.testing.assert_allclose(axis.plane_center, start_center + expected, atol=1e-8)
        np.testing.assert_allclose(rotation.center_and_size()[0], axis.plane_center)
        self.assertIs(manager.current_part, shape)
        preview = dialog._move_display.actors['moving']
        expected_center = preview.GetUserMatrix().MultiplyPoint((*center, 1.))[:3]
        dialog.accept()
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        commit_parametric_operation(manager, dialog)
        self.assertEqual(len(manager.parametric_graph.features), 2)
        step = manager.parametric_graph.features[-1]
        self.assertEqual(step.kind, 'move')
        np.testing.assert_allclose(step.parameters['translation'], translation, atol=1e-10)
        np.testing.assert_allclose(tuple(manager.current_part.center()), expected_center, atol=1e-7)
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Free Move screen grip.fcad')
            save_snapshot(snapshot, manager.current_part, [], [], feature_graph=manager.parametric_graph)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), manager.parametric_graph.to_data())
        np.testing.assert_allclose(tuple(reopened.latest_solid.center()), expected_center, atol=1e-7)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original_graph)

    def test_parallel_snap_is_view_aligned_and_cancel_restores_original(self):
        view, manager, dialog = self.fixture()
        shape = manager.current_part
        manager.move_increments = {'enabled': True, 'distance_mm': 4., 'angle_deg': 5.}
        axis, _ = dialog.handle.handles
        start = self.start(view, axis)
        gesture, *_ = axis.screen_drag
        end = start + QtCore.QPoint(52, -33)
        QtTest.QTest.mouseMove(view, end)
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=end)
        translation = dialog._move_values()[0]
        self.assertAlmostEqual(float(np.dot(translation, gesture.right)), 16.)
        self.assertAlmostEqual(float(np.dot(translation, gesture.up)), 12.)
        self.assertAlmostEqual(float(np.dot(translation, gesture.normal)), 0.)
        before = dialog._move_values()
        with patch.object(dialog, 'request_preview') as request:
            self.assertFalse(dialog.set_screen_grip_translation([1e18, 8., 4.]))
            request.assert_not_called()
        self.assertEqual(dialog._move_values(), before)
        dialog.reject()
        self.assertTrue(view.actors['main_part'].GetVisibility())
        self.assertIs(manager.current_part, shape)
        self.assertEqual(len(manager.parametric_graph.features), 1)

    def test_changed_camera_blocks_a_jump_and_grip_is_only_for_free_move(self):
        view, manager, dialog = self.fixture()
        axis, _ = dialog.handle.handles
        start = self.start(view, axis)
        shape = manager.current_part
        before = dialog._move_values()
        view.camera.SetParallelScale(65.)
        finish = start + QtCore.QPoint(40, 35)
        QtTest.QTest.mouseMove(view, finish)
        QtTest.QTest.mouseRelease(view, QtCore.Qt.LeftButton, pos=finish)
        self.assertEqual(dialog._move_values(), before)
        self.assertIs(manager.current_part, shape)
        self.assertIsNone(axis.screen_drag)
        self.assertIsNone(axis.hit_filter.active)
        dialog.move_mode.setCurrentIndex(dialog.move_mode.findData('translate'))
        dialog.finish_move_drag()
        self.assertFalse(dialog.handle.screen_grip)
        self.assertEqual(dialog.handle.hit_filter.grips, {})
        self.assertFalse(dialog.set_screen_grip_translation([1., 2., 3.]))
        dialog.move_mode.setCurrentIndex(dialog.move_mode.findData('free'))
        dialog.finish_move_drag()
        self.assertIn('screen', dialog.handle.handles[0].hit_filter.grips)

    def test_displacement_is_independent_of_clipping_and_reference_fields(self):
        view, _, dialog = self.fixture()
        axis, _ = dialog.handle.handles
        cursor = view.screen(axis.plane_center)
        gesture = ScreenPlaneDrag.begin(view.renderer, cursor, axis.plane_center)
        end = cursor + [21., 38.]
        before = gesture.displacement(view.renderer, end, None)
        view.camera.SetClippingRange(5., 1000.)
        np.testing.assert_allclose(gesture.displacement(view.renderer, end, None), before, atol=1e-9)
        self.assertAlmostEqual(float(np.dot(before, gesture.normal)), 0.)
        free = dialog.move_mode.findData('free')
        self.assertIn('плоскости экрана', dialog.move_mode_group.button(free).toolTip())


if __name__ == '__main__':
    unittest.main()
