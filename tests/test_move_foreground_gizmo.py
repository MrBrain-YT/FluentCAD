"""Check the real Qt/VTK Move gizmo on an opaque, off-origin body."""
import os
import unittest

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.extrude_dialog import TransformDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


class MoveForegroundGizmoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_white_controls_remain_visible_and_track_a_real_mouse_drag(self):
        # A standalone native render window avoids embedding OpenGL in a
        # headless Qt platform; input still travels through actual Qt events.
        class View(QtWidgets.QWidget):
            def __getattr__(self, name):
                return getattr(self.__dict__.get('scene'), name)

            def render(self):
                self.scene.render()

        scene = View()
        scene.resize(640, 500)
        ratio = scene.devicePixelRatioF()
        plotter = scene.scene = pv.Plotter(off_screen=True, window_size=(round(640 * ratio), round(500 * ratio)))
        self.addCleanup(plotter.close)
        self.addCleanup(scene.close)
        scene.show()
        self.app.processEvents()
        manager = ActionManager(scene)
        block = Feature.create('Opaque reference block', 'primitive', {
            'type': 'box', 'dimensions': [85, 65, 50], 'position': [35, 18, 7],
        })
        manager.install_parametric_graph(FeatureGraph([block]), reset_history=True)
        shape = manager.current_part
        center = np.asarray(tuple(shape.center()))
        scene.set_background('#344453')
        plotter.camera_position = [tuple(center + [105, -130, 105]), tuple(center), (0, 0, 1)]
        scene.camera.SetParallelProjection(True)
        scene.camera.SetParallelScale(75)
        manager.refresh_camera_clipping()
        dialog = TransformDialog(manager, 'move')
        self.addCleanup(dialog.close)
        dialog.scope.setCurrentIndex(dialog.scope.findData('all'))
        dialog.finish_move_drag()
        axis, rotation = dialog.handle.handles
        np.testing.assert_allclose(axis.plane_center, center)
        np.testing.assert_allclose(rotation.center_and_size()[0], center)
        np.testing.assert_allclose(dialog._move_values()[2], center)
        overlay = scene._fluent_overlay_renderer
        self.assertIs(overlay.GetActiveCamera(), scene.renderer.GetActiveCamera())
        self.assertGreater(overlay.GetLayer(), scene.renderer.GetLayer())
        self.assertFalse(overlay.GetPreserveDepthBuffer())
        lines = scene._fluent_handle_overlays
        self.assertEqual(len([name for name in lines if name.startswith('parameter_handle_rotate')]), 15)
        for name in ('move_pivot_center_fill', 'parameter_handle_rotateZ_knob_fill', 'parameter_handle_rotateX'):
            self.assertTrue(overlay.HasViewProp(lines[name][1]))
        self.assertTrue(all(overlay.HasViewProp(actor) for actor in scene._fluent_arrow_actors['move_axis_X']))
        for _, actor, layer in axis.plane_quads.entries.values():
            self.assertIs(layer, overlay)
            self.assertTrue(overlay.HasViewProp(actor))
        ratio = scene.devicePixelRatioF()
        renderer = scene.renderer

        def project(point):
            renderer.SetWorldPoint(*map(float, point), 1.0)
            renderer.WorldToDisplay()
            return np.asarray(renderer.GetDisplayPoint()[:2])

        def ui(point):
            x, y = project(point)
            return QtCore.QPoint(round(x / ratio), round(scene.height() - y / ratio))

        plotter.show(auto_close=False)
        before = scene.screenshot(return_img=True).copy()
        optional_image = os.environ.get('FLUENTCAD_GIZMO_TEST_IMAGE')
        if optional_image:
            scene.screenshot(optional_image)
        overlay.DrawOff()
        scene.render()
        plain = scene.screenshot(return_img=True)
        overlay.DrawOn()
        x, y = map(round, project(center))
        row = before.shape[0] - 1 - y
        area = slice(row - 6, row + 7), slice(x - 6, x + 7)
        self.assertGreater(np.count_nonzero(np.any(before[area] != plain[area], axis=2)), 15)

        start = np.mean(axis.hit_filter.segments['X'], axis=0)
        QtTest.QTest.mousePress(scene, QtCore.Qt.LeftButton, pos=ui(start))
        self.assertEqual(axis.hit_filter.active, 'X')
        QtTest.QTest.mouseMove(scene, ui(start + [12, 0, 0]))
        dialog.finish_move_drag()
        new_center = center + [dialog.controls['dX'].value(), 0, 0]
        self.assertAlmostEqual(new_center[0] - center[0], 12., delta=.8)
        np.testing.assert_allclose(axis.plane_center, new_center)
        np.testing.assert_allclose(rotation.center_and_size()[0], new_center)
        moved = dialog._move_display.actors['moving']
        np.testing.assert_allclose(moved.GetUserMatrix().MultiplyPoint((*center, 1.))[:3], new_center)
        QtTest.QTest.mouseRelease(scene, QtCore.Qt.LeftButton, pos=ui(start + [12, 0, 0]))
        self.assertIsNone(axis.hit_filter.active)

        knob = np.asarray(rotation.representations['Z'].GetWorldPosition())
        anchor = np.asarray(axis.plane_center)
        vector = knob - anchor
        end = anchor + np.array([vector[0] * np.cos(.4) - vector[1] * np.sin(.4),
                                 vector[0] * np.sin(.4) + vector[1] * np.cos(.4), vector[2]])
        QtTest.QTest.mousePress(scene, QtCore.Qt.LeftButton, pos=ui(knob))
        self.assertEqual(rotation.hit_filter.active, 'Z')
        QtTest.QTest.mouseMove(scene, ui(end))
        QtTest.QTest.mouseRelease(scene, QtCore.Qt.LeftButton, pos=ui(end))
        self.assertAlmostEqual(dialog.controls['rZ'].value(), np.degrees(.4), delta=4)
        self.assertIs(dialog._move_display.actors['moving'], moved)
        np.testing.assert_allclose(moved.GetUserMatrix().MultiplyPoint((*center, 1.))[:3], anchor)
        self.assertIs(manager.current_part, shape)
        dialog.reject()
        self.assertTrue(scene.actors['main_part'].GetVisibility())
        self.assertFalse(lines)
        self.assertFalse(scene._fluent_arrow_actors)
