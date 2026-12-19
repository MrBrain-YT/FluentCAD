"""Camera-only gestures preserve drawing state and refuse an edge-on pick."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PySide6 import QtCore, QtWidgets
from vtkmodules.vtkRenderingCore import vtkCamera, vtkRenderer

from UI.main.camera_transition import CameraTransition
from UI.main.content import LayoutManager
from UI.main.sketch_line_gesture import SketchLineGesture
from UI.main.view_controls import cube_navigation_allowed
from UI.model.ActionManager import ActionManager
from UI.model.tools.Line import Line


class RayRenderer:
    def __init__(self, points):
        self.points = points

    def SetDisplayPoint(self, x, y, depth):
        self.depth = depth

    def DisplayToWorld(self):
        pass

    def GetWorldPoint(self):
        return (*self.points[int(self.depth)], 1.)


class SketchCameraNavigationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_cube_uses_immediate_camera_change_independent_of_active_geometry(self):
        owner = LayoutManager.__new__(LayoutManager)
        frame = QtWidgets.QWidget()
        self.addCleanup(frame.deleteLater)
        camera = vtkCamera()
        camera.SetPosition(0., 0., 20.)
        camera.SetFocalPoint(0., 0., 0.)
        camera.ParallelProjectionOn()
        view = SimpleNamespace(camera=camera, renderer=SimpleNamespace(camera_set=False), render=Mock())
        start = np.array([3., 1., 0.])
        line = SimpleNamespace(points=[start], precision_expressions={'Length': '20 mm'})
        graph = object()
        owner.action_manager = manager = SimpleNamespace(
            active_tool=line, history_edit_graph=graph, sketch_editing=True, pending_sketch=True,
            selecting_sketch_plane=False, interaction_locked=False, refresh_camera_clipping=Mock())
        owner.camera_transition = CameraTransition(
            frame, view, manager, allow_sketch_navigation=lambda: cube_navigation_allowed(owner))
        self.assertTrue(cube_navigation_allowed(owner))
        initial = owner.camera_transition.snapshot()
        owner.run_cube_navigation('orient', (1., 1., 1.))
        changed = owner.camera_transition.snapshot()
        self.assertFalse(np.allclose(initial['position'], changed['position']))
        self.assertEqual(changed['focal'], initial['focal'])
        self.assertTrue(changed['parallel'])
        self.assertEqual(owner.camera_transition.animation.state(), QtCore.QAbstractAnimation.Stopped)
        owner.run_cube_navigation('drag', (0., 0., 1.), (.2, .4, .89))
        self.assertFalse(np.allclose(changed['position'], owner.camera_transition.snapshot()['position']))
        self.assertIs(manager.history_edit_graph, graph)
        self.assertIs(manager.active_tool, line)
        self.assertIs(line.points[0], start)
        self.assertEqual(line.precision_expressions, {'Length': '20 mm'})
        manager.interaction_locked = True
        self.assertFalse(owner.run_cube_navigation('orient', (1., 0., 0.)))
        self.assertFalse(owner.camera_transition.step_face('right'))

    def test_click_rays_stay_on_original_plane_and_edge_on_click_is_rejected(self):
        origin = np.array((0., 0., 2.))
        normal = np.array((0., 0., 1.))
        view = SimpleNamespace(renderer=RayRenderer(((1., 2., 12.), (5., 8., -8.))))
        manager = SimpleNamespace(plotter=view)
        np.testing.assert_allclose(ActionManager._screen_to_drawing_plane(manager, origin, normal, cursor=(30, 40)),
                                   (3., 5., 2.))
        view.renderer = RayRenderer(((1., 2., 2.1), (100001., 8., 2.11)))
        with self.assertRaisesRegex(ValueError, 'parallel'):
            ActionManager._screen_to_drawing_plane(manager, origin, normal, cursor=(30, 40))

    def test_edge_on_mouse_press_leaves_line_draft_and_numeric_value_unchanged(self):
        widget = QtWidgets.QWidget()
        self.addCleanup(widget.deleteLater)
        view = SimpleNamespace(iren=SimpleNamespace(interactor=Mock()))
        manager = SimpleNamespace(plotter=view, sketch_editing=True, interaction_locked=False,
                                  active_center=np.array((0., 0., 0.)), active_normal=np.array((0., 0., 1.)),
                                  _screen_to_drawing_plane=Mock(side_effect=ValueError('parallel')))
        line = Line(view, {'sketch_func': []}, manager)
        line.is_drawing = True
        line.points.append(np.array([2., 0., 0.]))
        line.precision_values = {'Length': 3.}
        manager.active_tool = line
        widget_filter = SketchLineGesture(widget, manager, lambda event_pos: (event_pos.x(), event_pos.y()))
        event = Mock()
        event.type.return_value = QtCore.QEvent.MouseButtonPress
        event.button.return_value = QtCore.Qt.LeftButton
        event.position.return_value = QtCore.QPointF(90., 75.)
        event.modifiers.return_value = QtCore.Qt.NoModifier
        with patch.object(line, 'pointer_press') as press:
            self.assertTrue(widget_filter.eventFilter(widget, event))
            press.assert_not_called()
        self.assertEqual(len(line.points), 1)
        np.testing.assert_allclose(line.points[0], [2., 0., 0.])
        self.assertEqual(line.precision_values, {'Length': 3.})
