"""Check the real Qt/VTK Move gizmo on an opaque, off-origin body."""
import os
import time
import unittest

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.extrude_dialog import TransformDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


def move_and_await_hover(widget, point):
    if (QtWidgets.QApplication.platformName() != 'xcb'
            or (QtGui.QCursor.pos() - widget.mapToGlobal(point)).manhattanLength() <= 2):
        QtTest.QTest.mouseMove(widget, point)
        return

    class Receipt(QtCore.QObject):
        arrived = False

        def eventFilter(self, watched, event):
            if event.type() == QtCore.QEvent.MouseMove and (event.position().toPoint() - point).manhattanLength() <= 2:
                self.arrived = True
            return False

    # XCB may only enqueue a passive cursor warp on QTest.mouseMove.
    # Wait for the matching viewport event, not for the result of the hover
    # assertion itself, so stale colors still fail the test.
    receipt = Receipt()
    widget.installEventFilter(receipt)
    try:
        QtTest.QTest.mouseMove(widget, point)
        cutoff = time.monotonic() + .2
        while not receipt.arrived and time.monotonic() < cutoff:
            QtTest.QTest.qWait(5)
        if not receipt.arrived:
            raise AssertionError(f'Hover event did not reach the viewport at {point!r}.')
    finally:
        widget.removeEventFilter(receipt)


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

            def mouseMoveEvent(self, event):
                self.passive_moves += 1
                super().mouseMoveEvent(event)


        scene = View()
        scene.passive_moves = 0
        scene.setMouseTracking(True)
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
        def ring_colors():
            return {key: lines['parameter_handle_rotate' + key + '_fill'][1].GetProperty().GetColor()
                    for key in 'XYZ'}

        initial_colors = ring_colors()
        self.assertEqual(len(set(initial_colors.values())), 1)
        for key in 'XYZ':
            arc = scene._fluent_handle_lines['parameter_handle_rotate' + key].points
            self.assertLess(float(np.linalg.norm(arc[0] - arc[-1])),
                            1.05 * rotation.center_and_size()[1])

        knob0 = np.asarray(rotation.representations['Z'].GetWorldPosition())
        # Hover changes only the proper cue and does not swallow viewer hover.
        before_hover = scene.passive_moves
        move_and_await_hover(scene, ui(knob0))
        self.assertGreater(scene.passive_moves, before_hover)
        hover = ring_colors()
        self.assertNotEqual(hover['Z'], initial_colors['Z'])
        self.assertEqual(hover['X'], initial_colors['X'])
        self.assertEqual(hover['Y'], initial_colors['Y'])
        if optional_image:
            scene.screenshot(optional_image.replace('.png', '-hover.png'))
        # Even a visible curve endpoint is not a knob hit target.
        arc_end = scene._fluent_handle_lines['parameter_handle_rotateZ'].points[-1]
        move_and_await_hover(scene, ui(arc_end))
        self.assertEqual(ring_colors(), initial_colors)
        QtTest.QTest.mousePress(scene, QtCore.Qt.LeftButton, pos=ui(arc_end))
        self.assertIsNone(rotation.hit_filter.active)
        QtTest.QTest.mouseRelease(scene, QtCore.Qt.LeftButton, pos=ui(arc_end))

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
        self.assertNotEqual(ring_colors()['Z'], initial_colors['Z'])
        self.assertEqual(ring_colors()['X'], initial_colors['X'])
        self.assertEqual(ring_colors()['Y'], initial_colors['Y'])
        QtTest.QTest.mouseRelease(scene, QtCore.Qt.LeftButton, pos=ui(end))
        move_and_await_hover(scene, ui(center))
        self.assertEqual(ring_colors(), initial_colors)
        self.assertAlmostEqual(dialog.controls['rZ'].value(), np.degrees(.4), delta=4)
        self.assertIs(dialog._move_display.actors['moving'], moved)
        np.testing.assert_allclose(moved.GetUserMatrix().MultiplyPoint((*center, 1.))[:3], anchor)
        self.assertIs(manager.current_part, shape)
        dialog.reject()
        self.assertTrue(scene.actors['main_part'].GetVisibility())
        self.assertFalse(lines)
        self.assertFalse(scene._fluent_arrow_actors)

    def test_cross_axis_rotation_keeps_y_accessible_after_a_quarter_turn_on_x(self):
        class View(QtWidgets.QWidget):
            def __getattr__(self, name):
                return getattr(self.__dict__.get('scene'), name)

            def render(self):
                self.scene.render()

        scene = View()
        scene.resize(640, 500)
        scene.setMouseTracking(True)
        ratio = scene.devicePixelRatioF()
        plotter = scene.scene = pv.Plotter(off_screen=True, window_size=(round(640 * ratio), round(500 * ratio)))
        self.addCleanup(plotter.close)
        self.addCleanup(scene.close)
        scene.show()
        self.app.processEvents()
        manager = ActionManager(scene)
        fixture = Feature.create('Reference block', 'primitive', {
            'type': 'box', 'dimensions': [85, 65, 50], 'position': [35, 18, 7],
        })
        manager.install_parametric_graph(FeatureGraph([fixture]), reset_history=True)
        shape = manager.current_part
        center = np.asarray(tuple(shape.center()))
        plotter.camera_position = [tuple(center + [112, 112, 112]), tuple(center), (0, 0, 1)]
        scene.camera.SetParallelProjection(True)
        scene.camera.SetParallelScale(75.)
        manager.refresh_camera_clipping()
        dialog = TransformDialog(manager, 'move')
        self.addCleanup(dialog.close)
        dialog.scope.setCurrentIndex(dialog.scope.findData('all'))
        dialog.finish_move_drag()
        axis, rotation = dialog.handle.handles
        plotter.show(auto_close=False)

        def project(point):
            scene.renderer.SetWorldPoint(*map(float, point), 1.)
            scene.renderer.WorldToDisplay()
            return np.asarray(scene.renderer.GetDisplayPoint()[:2]) / ratio

        def at(point):
            x, y = project(point)
            return QtCore.QPoint(round(x), round(scene.height() - y))

        for view in ('isometric', 'top'):
            if view == 'top':
                plotter.camera_position = [tuple(center + [0, 0, 168]), tuple(center), (0, 1, 0)]
                scene.camera.SetParallelProjection(True)
                scene.camera.SetParallelScale(75.)
            for angle in (85., 90., 95.):
                with self.subTest(view=view, x_angle=angle):
                    dialog.controls['rY'].setValue(0.)
                    dialog.controls['rX'].setValue(angle)
                    rotation.sync()
                    knobs = {k: np.asarray(rotation.representations[k].GetWorldPosition()) for k in 'XYZ'}
                    self.assertGreaterEqual(np.linalg.norm(project(knobs['X']) - project(knobs['Y'])), 19.9)
                    self.assertGreaterEqual(np.linalg.norm(project(center) - project(knobs['Y'])), 16.9)
                    start = at(knobs['Y'])
                    move_and_await_hover(scene, QtCore.QPoint(4, 4))
                    move_and_await_hover(scene, start)
                    self.assertEqual(rotation._hovered_ring, 'Y')
                    QtTest.QTest.mousePress(scene, QtCore.Qt.LeftButton, pos=start)
                    self.assertEqual(rotation.hit_filter.active, 'Y')
                    if view == 'isometric':
                        x, y, z = knobs['Y'] - center
                        rad = .32
                        end = at(center + [x * np.cos(rad) + z * np.sin(rad), y,
                                           z * np.cos(rad) - x * np.sin(rad)])
                    else:
                        end = start + QtCore.QPoint(0, -22)
                    QtTest.QTest.mouseMove(scene, end)
                    QtTest.QTest.mouseRelease(scene, QtCore.Qt.LeftButton, pos=end)
                    self.assertIsNone(rotation.hit_filter.active)
                    self.assertAlmostEqual(dialog.controls['rX'].value(), angle)
                    self.assertAlmostEqual(dialog.controls['rY'].value(), np.degrees(.32) if view == 'isometric' else 11.,
                                           delta=3.)
                    self.assertAlmostEqual(dialog.controls['rZ'].value(), 0.)
                    np.testing.assert_allclose(axis.plane_center, center)
                    self.assertIs(manager.current_part, shape)

        dialog.reject()
        self.assertIs(manager.current_part, shape)
        self.assertTrue(scene.actors['main_part'].GetVisibility())
        self.assertFalse(scene._fluent_handle_overlays)
