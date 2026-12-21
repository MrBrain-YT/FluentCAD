"""Named mouse presets route Qt input without mutating legacy custom settings."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
import vtk
from PySide6 import QtCore, QtGui, QtWidgets

from UI.main.marking_menu import MarkingGesture
from UI.main.mouse_navigation import MouseNavigation
from UI.main.scene_selection import SceneSelectionGesture
from UI.main.sketch_trim_gesture import SketchTrimGesture
from UI.main.preferences import preference_values
from UI.model.mouse_setup import (
    ALIAS_MOUSE_SETUP, CUSTOM_MOUSE_SETUP, FUSION_MOUSE_SETUP, INVENTOR_MOUSE_SETUP,
    POWERMILL_MOUSE_SETUP, SOLIDWORKS_MOUSE_SETUP, TINKERCAD_MOUSE_SETUP, available_mouse_setups,
)
import test_fusion_viewport_gestures as viewport_fixture


class MouseSetupTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        viewport_fixture.FusionViewportGesturesTest.setUpClass()
        cls.app = viewport_fixture.FusionViewportGesturesTest.app

    viewport = viewport_fixture.FusionViewportGesturesTest.viewport
    send = viewport_fixture.FusionViewportGesturesTest.send
    drag = viewport_fixture.FusionViewportGesturesTest.drag

    def router(self):
        canvas = self.viewport()
        manager = SimpleNamespace(sketch_editing=False, status_callback=Mock())
        router = MouseNavigation(canvas, manager)
        router._navigate = lambda operation, *args, **kwargs: operation(*args, **kwargs)
        router.zoom, router.pan, router.orbit = Mock(), Mock(), Mock()
        return canvas, router

    def wheel(self, viewport, modifiers):
        point = QtCore.QPointF(130, 120)
        event = QtGui.QWheelEvent(point, point, QtCore.QPoint(), QtCore.QPoint(0, 120),
                                  QtCore.Qt.NoButton, modifiers, QtCore.Qt.NoScrollPhase, False)
        self.app.sendEvent(viewport, event)

    def test_solidworks_middle_and_control_pan_and_only_shift_wheel_zooms(self):
        canvas, router = self.router()
        router.set_mouse_setup(SOLIDWORKS_MOUSE_SETUP)
        middle = QtCore.Qt.MiddleButton
        self.drag(canvas, [(100, 160), (120, 140)], button=middle)
        router.orbit.assert_called_once()
        router.pan.assert_not_called()
        self.drag(canvas, [(100, 160), (120, 140)], QtCore.Qt.ControlModifier, middle)
        router.pan.assert_called_once()
        self.drag(canvas, [(100, 160), (120, 140)], QtCore.Qt.ShiftModifier | QtCore.Qt.ControlModifier, middle)
        self.wheel(canvas, QtCore.Qt.NoModifier)
        self.wheel(canvas, QtCore.Qt.ShiftModifier | QtCore.Qt.AltModifier)
        router.zoom.assert_not_called()
        self.wheel(canvas, QtCore.Qt.ShiftModifier)
        router.zoom.assert_called_once_with(QtCore.QPointF(130, 120), router.zoom_base)

    def test_fusion_does_not_override_custom_setting_after_switching_back(self):
        canvas, router = self.router()
        middle = QtCore.Qt.MiddleButton
        router.middle_orbits = True
        router.set_mouse_setup(FUSION_MOUSE_SETUP)
        self.drag(canvas, [(100, 160), (130, 140)], button=middle)
        router.pan.assert_called_once()
        self.drag(canvas, [(100, 160), (130, 140)], QtCore.Qt.ShiftModifier, middle)
        router.orbit.assert_called_once()
        self.drag(canvas, [(100, 160), (100, 130)], QtCore.Qt.ShiftModifier | QtCore.Qt.ControlModifier, middle)
        self.wheel(canvas, QtCore.Qt.NoModifier)
        self.assertEqual(router.zoom.call_count, 2)
        router.set_mouse_setup(CUSTOM_MOUSE_SETUP)
        self.drag(canvas, [(100, 160), (130, 140)], button=middle)
        self.assertEqual(router.orbit.call_count, 2)
        self.assertTrue(router.middle_orbits)

    def test_switch_mid_gesture_clears_old_motion_and_saved_legacy_settings_fall_back(self):
        canvas, router = self.router()
        middle = QtCore.Qt.MiddleButton
        self.send(canvas, QtCore.QEvent.MouseButtonPress, (90, 95), button=middle)
        self.assertEqual(router.active_button, middle)
        router.set_mouse_setup(SOLIDWORKS_MOUSE_SETUP)
        self.send(canvas, QtCore.QEvent.MouseMove, (130, 140), button=middle)
        self.send(canvas, QtCore.QEvent.MouseButtonRelease, (130, 140), button=middle)
        self.assertIsNone(router.active_button)
        router.orbit.assert_not_called()
        router.pan.assert_not_called()
        with TemporaryDirectory() as folder:
            prefs = QtCore.QSettings(str(Path(folder) / 'prefs.ini'), QtCore.QSettings.IniFormat)
            prefs.setValue('preferences/middle_orbits', True)
            self.assertEqual(preference_values(prefs)['mouse_setup'], CUSTOM_MOUSE_SETUP)
            self.assertTrue(preference_values(prefs)['middle_orbits'])
            prefs.setValue('preferences/mouse_setup', SOLIDWORKS_MOUSE_SETUP)
            self.assertEqual(preference_values(prefs)['mouse_setup'], SOLIDWORKS_MOUSE_SETUP)
            prefs.setValue('preferences/mouse_setup', 'unavailable profile')
            self.assertEqual(preference_values(prefs)['mouse_setup'], CUSTOM_MOUSE_SETUP)


    def test_alias_exact_button_chords_bypass_trim_and_select_only_when_reserved(self):
        canvas, router = self.router()
        router.set_mouse_setup(ALIAS_MOUSE_SETUP)
        manager = router.manager
        manager.scene_selection_enabled = lambda: True
        manager.clear_scene_hover = Mock()
        manager.sketch_point_drag_at = Mock(return_value=False)
        manager.begin_placed_dimension_drag = Mock(return_value=None)
        manager.select_scene_rectangle = Mock()
        manager.sketch_modifier = SimpleNamespace(command='trim', begin_stroke=Mock(return_value=False))
        manager.active_tool = None
        manager.interaction_locked = False
        manager.sketch_editing = True
        select = SceneSelectionGesture(canvas, manager, navigation_press=router.reserves_mouse_press)
        trim = SketchTrimGesture(canvas, manager, select._display_point, navigation_press=router.reserves_mouse_press)
        self.assertIsNotNone(trim)
        marking = MarkingGesture(canvas, Mock(), enabled=lambda: True, navigation_press=router.reserves_mouse_press)
        menu = marking.open_menu = Mock()
        held = QtCore.Qt.ShiftModifier | QtCore.Qt.AltModifier
        for button, operation in ((QtCore.Qt.LeftButton, router.orbit), (QtCore.Qt.MiddleButton, router.pan),
                                  (QtCore.Qt.RightButton, router.zoom)):
            with self.subTest(button=button):
                self.drag(canvas, [(160, 120), (125, 160)], held, button)
                operation.assert_called_once()
        self.assertIsNone(select.press)
        self.assertIsNone(trim.session)
        self.assertIsNone(marking.stroke)
        manager.sketch_point_drag_at.assert_not_called()
        manager.sketch_modifier.begin_stroke.assert_not_called()
        manager.select_scene_rectangle.assert_not_called()
        menu.assert_not_called()
        self.wheel(canvas, QtCore.Qt.NoModifier)
        self.assertEqual(router.zoom.call_count, 1)
        self.send(canvas, QtCore.QEvent.MouseButtonPress, (160, 120))
        manager.sketch_modifier.begin_stroke.assert_called_once()

    def test_tinkercad_preserves_right_click_but_right_drag_never_opens_marking_menu(self):
        canvas, router = self.router()
        canvas.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        router.set_mouse_setup(TINKERCAD_MOUSE_SETUP)
        marking = MarkingGesture(canvas, Mock(), enabled=lambda: True, navigation_press=router.reserves_mouse_press)
        marking.open_menu = Mock()
        canvas.customContextMenuRequested.connect(marking.open_menu)
        origin = QtCore.QPoint(100, 120)
        right = QtCore.Qt.RightButton
        press, release = QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease
        self.send(canvas, press, (origin.x(), origin.y()), button=right)
        def context(reason):
            self.app.sendEvent(canvas, QtGui.QContextMenuEvent(reason, origin, canvas.mapToGlobal(origin)))

        context(QtGui.QContextMenuEvent.Mouse)
        marking.open_menu.assert_not_called()
        self.send(canvas, release, (origin.x(), origin.y()), button=right)
        context(QtGui.QContextMenuEvent.Mouse)
        marking.open_menu.assert_called_once_with(origin)
        router.orbit.assert_not_called()
        self.drag(canvas, [(100, 120), (101, 121), (180, 155)], button=right)
        router.orbit.assert_called_once()
        self.assertEqual(marking.open_menu.call_count, 1)
        context(QtGui.QContextMenuEvent.Keyboard)
        self.assertEqual(marking.open_menu.call_count, 2)
        self.drag(canvas, [(100, 120), (180, 155)], button=QtCore.Qt.MiddleButton)
        router.pan.assert_called_once()

    def test_powermill_presets_route_screen_axes_and_transient_zoom_box_then_cancel(self):
        canvas, router = self.router()
        router.set_mouse_setup(POWERMILL_MOUSE_SETUP)
        router.orbit_screen_axis = Mock()
        router.zoom_to_window = Mock(return_value=True)
        middle = QtCore.Qt.MiddleButton
        start, end = (105, 150), (170, 100)
        self.drag(canvas, [start, end], button=middle)
        router.orbit.assert_called_once_with(QtCore.QPointF(65, -50), custom=True, show_pivot=True,
                                            respect_constraint=False)
        self.drag(canvas, [start, end], QtCore.Qt.ShiftModifier, middle)
        router.pan.assert_called_once()
        axes = QtCore.Qt.ShiftModifier | QtCore.Qt.AltModifier
        for axis, button in (('x', QtCore.Qt.LeftButton), ('y', middle), ('z', QtCore.Qt.RightButton)):
            self.drag(canvas, [start, end], axes, button)
            router.orbit_screen_axis.assert_called_with(axis, QtCore.QPointF(*start), QtCore.QPointF(*end))
        box = QtCore.Qt.ShiftModifier | QtCore.Qt.ControlModifier
        self.send(canvas, QtCore.QEvent.MouseButtonPress, start, box, middle)
        self.assertTrue(router.transient_box)
        self.assertIsNone(router.mode)
        self.assertTrue(router.cancel_pivot_click())  # shared Escape path
        self.send(canvas, QtCore.QEvent.MouseButtonRelease, end, box, middle)
        router.zoom_to_window.assert_not_called()
        self.drag(canvas, [start, end], box, middle)
        self.assertFalse(router.transient_box)
        self.assertIsNone(router.window_origin)
        router.zoom_to_window.assert_called_once_with(QtCore.QRect(QtCore.QPoint(*start), QtCore.QPoint(*end)).normalized())
        router.manager.status_callback.assert_called_once_with('Zoomed to the selected area.')

    def test_native_screen_rotations_and_zoom_box_change_camera_not_model(self):
        canvas = self.viewport()
        renderer, window = vtk.vtkRenderer(), vtk.vtkGenericOpenGLRenderWindow()
        window.AddRenderer(renderer)
        window.SetSize(400, 300)
        canvas.renderer, canvas.ren_win = renderer, window
        canvas.camera, canvas.actors = renderer.GetActiveCamera(), {}
        canvas.render = Mock()
        manager = SimpleNamespace(sketch_editing=False, status_callback=Mock())
        router = MouseNavigation(canvas, manager)
        router.set_mouse_setup(POWERMILL_MOUSE_SETUP)
        axes = QtCore.Qt.ShiftModifier | QtCore.Qt.AltModifier

        def reset():
            cam = canvas.camera
            cam.SetPosition(0., 0., 15.)
            cam.SetFocalPoint(0., 0., 0.)
            cam.SetViewUp(0., 1., 0.)
            cam.ParallelProjectionOn()
            cam.SetParallelScale(7.)
            cam.SetClippingRange(.1, 200.)

        for axis, button, displacement in (('x', QtCore.Qt.LeftButton, 1), ('y', QtCore.Qt.MiddleButton, 0)):
            reset()
            self.drag(canvas, [(100, 150), (140, 110)], axes, button)
            pose = np.asarray(canvas.camera.GetPosition())
            self.assertGreater(abs(pose[displacement]), .01, axis)
            self.assertAlmostEqual(pose[1 - displacement], 0.)
            np.testing.assert_allclose(canvas.camera.GetFocalPoint(), (0, 0, 0), atol=1e-10)
            self.assertAlmostEqual(np.linalg.norm(pose), 15.)
        reset()
        self.drag(canvas, [(290, 150), (200, 66)], axes, QtCore.Qt.RightButton)
        np.testing.assert_allclose(canvas.camera.GetDirectionOfProjection(), (0, 0, -1), atol=1e-10)
        self.assertGreater(abs(canvas.camera.GetViewUp()[0]), .8)
        reset()
        box = QtCore.Qt.ShiftModifier | QtCore.Qt.ControlModifier
        self.drag(canvas, [(140, 100), (220, 180)], box, QtCore.Qt.MiddleButton)
        self.assertLess(canvas.camera.GetParallelScale(), 4.)
        self.assertGreater(np.linalg.norm(canvas.camera.GetFocalPoint()), .1)
        canvas.render.assert_called()

    def test_inventor_is_windows_only_and_function_chords_reset_on_focus_loss(self):
        self.assertNotIn(INVENTOR_MOUSE_SETUP, available_mouse_setups('linux'))
        self.assertNotIn(INVENTOR_MOUSE_SETUP, available_mouse_setups('darwin'))
        windows = available_mouse_setups('win32')
        self.assertIn(INVENTOR_MOUSE_SETUP, windows)
        canvas, router = self.router()

        def key(kind, code, mods=QtCore.Qt.NoModifier):
            event = QtGui.QKeyEvent(kind, code, mods)
            self.app.sendEvent(canvas, event)
            return event

        with patch('UI.model.mouse_setup.available_mouse_setups', return_value=windows):
            router.set_mouse_setup(INVENTOR_MOUSE_SETUP)
            keys = (QtCore.Qt.Key_F2, QtCore.Qt.Key_F3, QtCore.Qt.Key_F4)
            press, release = QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease
            for code, action in zip(keys, (router.pan, router.zoom, router.orbit), strict=True):
                key(press, code)
                self.drag(canvas, [(70, 120), (120, 75)])
                action.assert_called_once()
                key(release, code, QtCore.Qt.ShiftModifier)
                self.assertFalse(router.function_keys)
            key(press, keys[0])
            self.app.sendEvent(canvas, QtGui.QFocusEvent(QtCore.QEvent.FocusOut))
            self.drag(canvas, [(70, 120), (120, 75)])
            self.assertFalse(router.function_keys)
            self.assertEqual(router.pan.call_count, 1)


if __name__ == '__main__':
    unittest.main()
