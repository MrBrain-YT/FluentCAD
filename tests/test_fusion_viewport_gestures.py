"""Regression tests for mouse navigation and the Fusion selection conventions."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
import pyvista as pv
import vtk

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.mouse_navigation import MouseNavigation
from UI.main.scene_selection import SceneSelectionGesture
from UI.model.ActionManager import ActionManager
from UI.model.selection_window import LassoWindow


class FusionViewportGesturesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def viewport(self):
        viewport = QtWidgets.QWidget()
        self.addCleanup(viewport.close)
        viewport.resize(400, 300)
        viewport.ren_win = SimpleNamespace(GetSize=lambda: (400, 300))
        return viewport

    def send(self, viewport, event_type, xy, modifiers=QtCore.Qt.NoModifier,
             button=QtCore.Qt.LeftButton):
        changed = QtCore.Qt.NoButton if event_type == QtCore.QEvent.MouseMove else button
        held = QtCore.Qt.NoButton if event_type == QtCore.QEvent.MouseButtonRelease else button
        point = QtCore.QPointF(*xy)
        self.app.sendEvent(viewport, QtGui.QMouseEvent(event_type, point, point, changed, held, modifiers))

    def drag(self, viewport, points, modifiers=QtCore.Qt.NoModifier, button=QtCore.Qt.LeftButton):
        self.send(viewport, QtCore.QEvent.MouseButtonPress, points[0], modifiers, button)
        for point in points[1:]:
            self.send(viewport, QtCore.QEvent.MouseMove, point, modifiers, button)
        self.send(viewport, QtCore.QEvent.MouseButtonRelease, points[-1], modifiers, button)

    def test_shift_adds_ctrl_toggles_and_lasso_uses_direction_not_end_x(self):
        viewport = self.viewport()
        manager = SimpleNamespace(scene_selection_enabled=lambda: True, clear_scene_hover=Mock(),
                                  selection_shape='lasso', sketch_point_drag_at=lambda _: False,
                                  select_scene_rectangle=Mock())
        gesture = SceneSelectionGesture(viewport, manager)
        self.assertIsNotNone(gesture)
        clockwise = [(60, 60), (140, 60), (140, 135), (60, 135), (60, 60)]
        counterclockwise = list(reversed(clockwise))
        self.drag(viewport, clockwise, QtCore.Qt.ShiftModifier)
        self.drag(viewport, counterclockwise, QtCore.Qt.ControlModifier)
        first, second = [call.kwargs for call in manager.select_scene_rectangle.call_args_list]
        self.assertFalse(first['crossing'])
        self.assertTrue(first['extend'])
        self.assertNotIn('toggle', first)
        self.assertTrue(second['crossing'])
        self.assertTrue(second['extend'])
        self.assertTrue(second['toggle'])

    def test_lasso_containment_does_not_select_intersecting_objects(self):
        renderer = vtk.vtkRenderer()
        render_window = vtk.vtkGenericOpenGLRenderWindow()
        render_window.AddRenderer(renderer)
        render_window.SetSize(400, 300)
        camera = renderer.GetActiveCamera()
        camera.ParallelProjectionOn()
        camera.SetParallelScale(3)
        camera.SetPosition(0, 0, 10)
        camera.SetFocalPoint(0, 0, 0)
        camera.SetClippingRange(.1, 100)
        polygon = [(150, 100), (250, 100), (250, 200), (150, 200)]
        contained = pv.Line((-.5, 0, 0), (.5, 0, 0))
        crossing = pv.Line((-2, 0, 0), (2, 0, 0))
        include = LassoWindow(renderer, polygon, crossing=True)
        enclose = LassoWindow(renderer, polygon, crossing=False)
        self.assertTrue(include.matching_cells(crossing).all())
        self.assertFalse(enclose.matching_cells(crossing).any())
        self.assertTrue(enclose.matching_cells(contained).all())

    def test_paint_samples_between_mouse_moves_without_replaying_click(self):
        viewport = self.viewport()
        viewport.mousePressEvent = Mock()
        manager = SimpleNamespace(scene_selection_enabled=lambda: True, clear_scene_hover=Mock(),
                                  selection_shape='paint', sketch_point_drag_at=Mock(return_value=True),
                                  select_scene_paint=Mock())
        gesture = SceneSelectionGesture(viewport, manager)
        self.assertIsNotNone(gesture)
        self.drag(viewport, [(40, 100), (80, 100)], QtCore.Qt.ControlModifier)
        manager.sketch_point_drag_at.assert_not_called()
        viewport.mousePressEvent.assert_not_called()
        samples, = manager.select_scene_paint.call_args.args
        self.assertEqual(samples[0], (40., 199.))
        self.assertEqual(samples[-1], (80., 199.))
        self.assertGreater(len(samples), 10)
        self.assertEqual(manager.select_scene_paint.call_args.kwargs, {'extend': True, 'toggle': True})

    def test_painted_targets_toggle_once_and_restore_pointer(self):
        manager = ActionManager(None)
        interactor = vtk.vtkRenderWindowInteractor()
        interactor.SetEventPosition(95, 92)
        manager.plotter = SimpleNamespace(iren=SimpleNamespace(interactor=interactor), render=Mock())
        manager._pick_scene_target = lambda: ('face', 1 if interactor.GetEventPosition()[0] < 20 else 2)
        manager._refresh_profile_selection = Mock()
        manager._highlight_selected_faces = Mock()
        manager.redraw_selected_edges = Mock()
        manager.selected_face_ids = {1, 3}
        manager.select_scene_paint([(10, 0), (11, 0), (21, 0), (22, 0)], extend=True, toggle=True)
        self.assertEqual(manager.selected_face_ids, {2, 3})
        self.assertEqual(interactor.GetEventPosition(), (95, 92))
        manager.plotter.render.assert_called_once()

    def test_middle_drag_zoom_and_custom_orbit_stay_on_the_picked_pivot(self):
        viewport = self.viewport()
        viewport.camera = vtk.vtkCamera()
        viewport.camera.SetPosition(0, 0, 10)
        viewport.camera.SetFocalPoint(0, 0, 0)
        viewport.camera.ParallelProjectionOn()
        viewport.renderer = vtk.vtkRenderer()
        viewport.render = Mock()
        viewport.actors = {}
        manager = SimpleNamespace(sketch_editing=False, status_callback=Mock())
        navigation = MouseNavigation(viewport, manager)
        navigation.zoom = Mock()
        pan = navigation.pan = Mock()
        navigation._body_at = Mock(return_value=np.array([2., 1., 0.]))
        middle = QtCore.Qt.MiddleButton
        modifiers = QtCore.Qt.ControlModifier | QtCore.Qt.ShiftModifier
        self.drag(viewport, [(100, 180), (100, 150)], modifiers, middle)
        navigation.zoom.assert_called_once_with(QtCore.QPointF(100, 180), navigation.zoom_base)
        pan.assert_not_called()

        navigation.choose_orbit_center()
        self.send(viewport, QtCore.QEvent.MouseButtonPress, (150, 170))
        self.send(viewport, QtCore.QEvent.MouseButtonRelease, (150, 170))
        self.assertIsNone(navigation.mode)
        center = navigation.orbit_center
        self.assertIsNotNone(center)
        camera = viewport.camera
        position, focal = np.asarray(camera.GetPosition()), np.asarray(camera.GetFocalPoint())
        self.drag(viewport, [(100, 180), (165, 155)], QtCore.Qt.ShiftModifier, middle)
        self.assertFalse(np.allclose(camera.GetPosition(), position))
        for before, after in ((position, camera.GetPosition()), (focal, camera.GetFocalPoint())):
            self.assertAlmostEqual(np.linalg.norm(before - center), np.linalg.norm(np.asarray(after) - center))
        navigation.set_orbit_center()
        self.assertIsNone(navigation.orbit_center)
