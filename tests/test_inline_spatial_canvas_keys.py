"""Keyboard selection is scoped to the real 3D sketch viewport."""
from unittest import TestCase

import numpy as np
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

import test_native_sketch_dimension_edit as native
from UI.main.spatial_sketch_manipulator import PLANE_AXES

KEY = QtCore.Qt.Key
MOD = QtCore.Qt.KeyboardModifier


class SpatialCanvasKeyTest(TestCase):
    def setUp(self):
        fixture = native.NativeSketchDimensionTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.view, self.scene, self.manager = fixture.view, fixture.plotter, fixture.manager
        self.window = fixture.window
        self.session = self.view.sketch_palette.spatial_editor
        self.session.checkbox.setChecked(True)
        self.assertTrue(self.view.start_inline_spatial('line'))
        self.focus_canvas()

    def focus_canvas(self):
        self.window.activateWindow()
        self.scene.setFocus()
        QtTest.QTest.qWait(45)
        self.assertTrue(self.scene.hasFocus())

    def camera(self):
        camera = self.scene.camera
        return camera.position, camera.focal_point, camera.up, camera.parallel_scale

    def send(self, key, mods=MOD.NoModifier):
        QtTest.QTest.keyClick(self.scene, key, mods)

    def test_hotkeys_change_visible_work_frame_without_adding_a_point_or_moving_the_camera(self):
        self.scene.camera.position = (26., -27., 36.)
        self.scene.camera.focal_point = (0., 0., 0.)
        self.scene.camera.up = (0., 0., 1.)
        self.scene.reset_camera_clipping_range()
        self.scene.render()
        before = self.camera()
        draft = self.manager.history_edit_graph.to_data()
        self.send(KEY.Key_X)
        self.assertEqual(self.session.axis_lock.currentData(), -1)
        self.assertEqual(self.session.points, [])
        self.send(KEY.Key_X, MOD.ShiftModifier)
        self.assertEqual(self.session.plane.currentText(), 'YZ')
        self.assertTrue(self.session.add_point([2., 1., 3.]))
        manipulator = self.session.manipulator
        for plane, normal_key, axis_key, axis in (
            ('XY', KEY.Key_Z, KEY.Key_X, 0), ('XZ', KEY.Key_Y, KEY.Key_Z, 2), ('YZ', KEY.Key_X, KEY.Key_Y, 1),
        ):
            with self.subTest(plane=plane):
                self.send(normal_key, MOD.ShiftModifier)
                self.assertEqual((self.session.plane.currentText(), self.session.axis_lock.currentData()), (plane, -1))
                self.send(axis_key)
                self.assertEqual(self.session.axis_lock.currentData(), axis)
                self.assertEqual(manipulator.locked, axis)
                origin, u, v = self.session.working_grid_frame()
                sketch_origin, axes = self.session.basis()
                n = PLANE_AXES[plane][2]
                last = np.array([2., 1., 3.])
                np.testing.assert_allclose(origin, sketch_origin + last[n] * axes[n])
                np.testing.assert_allclose(manipulator.anchor, sketch_origin + last @ axes)
                np.testing.assert_allclose(u, axes[PLANE_AXES[plane][0]])
                np.testing.assert_allclose(v, axes[PLANE_AXES[plane][1]])
                repeated = QtGui.QKeyEvent(QtCore.QEvent.KeyPress, axis_key, MOD.NoModifier,
                                           'xyz'[axis], True)
                QtWidgets.QApplication.sendEvent(self.scene, repeated)
                self.assertTrue(repeated.isAccepted())
                self.assertEqual(self.session.axis_lock.currentData(), axis)
                self.send(axis_key)
                self.assertEqual(self.session.axis_lock.currentData(), -1)
        self.assertEqual(self.session.points, [[2., 1., 3.]])
        self.assertEqual(self.manager.history_edit_graph.to_data(), draft)
        self.assertEqual(self.camera(), before)
        self.assertIs(self.session.manipulator, manipulator)

    def test_edge_on_plane_is_refused_and_xyz_fields_keep_focus_and_formula_input(self):
        self.scene.camera.position = (0., 0., 35.)
        self.scene.camera.focal_point = (0., 0., 0.)
        self.scene.camera.up = (0., 1., 0.)
        self.scene.reset_camera_clipping_range()
        self.scene.render()
        self.assertTrue(self.session.add_point([1., 1., 0.]))
        before = self.camera()
        self.send(KEY.Key_X)
        self.assertEqual(self.session.axis_lock.currentData(), 0)
        self.send(KEY.Key_X, MOD.ShiftModifier)  # YZ is edge-on
        self.assertEqual(self.session.plane.currentText(), 'XY')
        self.assertEqual(self.session.axis_lock.currentData(), 0)
        self.assertEqual(self.camera(), before)
        x, y, z = self.session.coordinates
        x.setFocus()
        x.selectAll()
        QtTest.QTest.keyClicks(x, 'size + 1')
        self.assertEqual(x.text(), 'size + 1')
        self.assertEqual(self.session.axis_lock.currentData(), 0)
        y.setValue(6.)
        z.setValue(8.)
        self.assertTrue(self.session.add_typed_point())
        self.assertEqual(self.session.points[-1], [4., 6., 8.])

    def test_orbit_to_end_on_view_does_not_prevent_unlocking_the_current_axis(self):
        self.assertTrue(self.session.add_point([1., 1., 0.]))
        self.send(KEY.Key_X)
        self.assertEqual(self.session.axis_lock.currentData(), 0)
        self.scene.camera.position = (35., 0., 0.)
        self.scene.camera.focal_point = (0., 0., 0.)
        self.scene.camera.up = (0., 0., 1.)
        self.scene.reset_camera_clipping_range()
        self.scene.render()
        before = self.camera()
        self.assertIsNone(self.session.manipulator.axis_plane(0))
        self.send(KEY.Key_X)
        self.assertEqual(self.session.axis_lock.currentData(), -1)
        self.assertEqual(self.session.plane.currentText(), 'XY')
        self.assertEqual(self.camera(), before)
        self.assertEqual(self.session.points, [[1., 1., 0.]])

    def test_global_shortcut_does_not_run_during_spatial_draw_and_returns_after_stop(self):
        calls = []
        shortcut, _ = self.view.shortcut_registry['Sketch: Normal / Construction']
        shortcut.activated.connect(lambda: calls.append('x'))
        self.send(KEY.Key_X)
        self.assertFalse(calls)
        self.assertTrue(self.session.add_point([2., 1., 0.]))
        self.send(KEY.Key_X)
        self.assertEqual(self.session.axis_lock.currentData(), 0)
        self.assertFalse(calls)
        self.assertTrue(self.session.stop())
        self.send(KEY.Key_X)
        self.assertEqual(calls, ['x'])

    def test_russian_layout_uses_the_same_physical_axis_keys(self):
        self.assertTrue(self.session.add_point([2., 1., 0.]))
        # Qt can provide the Cyrillic Unicode value rather than Key_X on the
        # Russian layout. Use the same key event route as the physical input.
        for character, expected in (('ч', 0), ('н', 1), ('н', -1)):
            with self.subTest(character=character, expected=expected):
                event = QtGui.QKeyEvent(QtCore.QEvent.KeyPress, ord(character.upper()),
                                        MOD.NoModifier, character)
                QtWidgets.QApplication.sendEvent(self.scene, event)
                self.assertEqual(self.session.axis_lock.currentData(), expected)
        self.assertEqual(self.session.points, [[2., 1., 0.]])
