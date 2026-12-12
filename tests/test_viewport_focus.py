"""A pane is promoted before the next original press or scroll is dispatched."""
from pathlib import Path
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
import vtk

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.main.mouse_navigation import MouseNavigation
from UI.main.viewport_focus import ViewportFocus, logical_pane_rect
from UI.model.multi_view_scene import MultiViewScene


class ViewportFocusTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        widget = self.widget = QtWidgets.QWidget()
        self.widget.resize(600, 400)
        window = vtk.vtkRenderWindow()
        window.SetSize(750, 500)
        primary = vtk.vtkRenderer()
        window.AddRenderer(primary)
        plotter = Mock(spec=['ren_win', 'renderer', 'actors'])
        plotter.ren_win, plotter.renderer, plotter.actors = window, primary, {}
        self.scene = MultiViewScene(plotter)
        self.addCleanup(self.close_viewport)
        self.available = True
        self.focus = ViewportFocus(widget, self.scene, lambda: self.available)
        self.scene.set_layout('quad')

    def close_viewport(self):
        # Keep the Python scene and filters alive while Qt destroys its native
        # widget/children (including the navigation timer and pivot marker).
        # Otherwise GC can tear that graph down during a later test's Qt input.
        self.widget.close()
        self.widget.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(self.widget, QtCore.QEvent.DeferredDelete)
        self.scene.close()

    def test_promotes_another_pane_without_eating_the_existing_click(self):
        seen = []

        class EarlierFilter(QtCore.QObject):
            def eventFilter(_, watched, event):
                if event.type() == QtCore.QEvent.MouseButtonPress:
                    seen.append(self.scene.active)
                return False

        first = EarlierFilter(self.widget)
        self.widget.removeEventFilter(self.focus)
        self.widget.installEventFilter(first)
        self.widget.installEventFilter(self.focus)
        self.press(175, 70)
        self.assertEqual(seen, ['top'])
        self.assertEqual(self.scene.active, 'top')
        self.assertEqual(self.focus.viewport_rect(), QtCore.QRect(0, 0, 300, 200))

    def test_protects_active_operations_from_clicks_in_another_pane(self):
        self.available = False
        self.assertTrue(self.focus.eventFilter(self.widget, self.mouse_press(175, 70)))
        self.assertEqual(self.scene.active, 'model')
        self.assertFalse(self.focus.eventFilter(self.widget, self.mouse_press(415, 70)))

    def navigation_with_body(self):
        widget = self.widget
        plotter = self.scene.plotter
        widget.renderer, widget.ren_win, widget.actors = plotter.renderer, plotter.ren_win, plotter.actors
        widget.camera = self.scene.primary_camera
        widget.render = Mock()
        body = vtk.vtkCubeSource()
        body.SetBounds(-2, 2, -3, 3, -4, 4)
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputConnection(body.GetOutputPort())
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        widget.renderer.AddActor(actor)
        widget.actors['main_part'] = actor
        manager = SimpleNamespace(sketch_editing=False, status_callback=Mock())
        self.command_active = False
        nav = MouseNavigation(widget, manager, pivot_shortcut_enabled=lambda: not self.command_active)
        nav.input_rect = self.focus.viewport_rect
        # Event-filter order matches application setup (focus before navigation).
        widget.removeEventFilter(self.focus)
        widget.installEventFilter(self.focus)
        self.scene.activate('top')
        widget.camera.SetPosition(0, 0, 25)
        widget.camera.SetFocalPoint(0, 0, 0)
        widget.camera.SetViewUp(0, 1, 0)
        widget.camera.ParallelProjectionOn()
        widget.camera.SetParallelScale(9)
        widget.camera.SetClippingRange(.1, 100)
        self.scene.activate('model')
        return nav, actor

    def test_shift_middle_click_sets_exact_pick_in_promoted_pane_without_render(self):
        nav, actor = self.navigation_with_body()
        button, shift = QtCore.Qt.MiddleButton, QtCore.Qt.ShiftModifier
        point = QtCore.QPoint(163, 115)
        QtTest.QTest.mouseClick(self.widget, button, shift, point)
        self.assertEqual(self.scene.active, 'top')
        center = nav.orbit_center.copy()
        self.assertAlmostEqual(center[2], 4.)
        self.assertGreater(center[0], .5)
        self.assertLess(center[1], -.5)
        self.widget.render.assert_not_called()

        # Orbit starts from the existing pivot rather than the pointer's new location.
        camera = self.widget.camera
        before, right_before = np.asarray(camera.GetPosition()), self.scene.cameras['right'].GetPosition()
        self.middle_event(QtCore.QEvent.MouseButtonPress, 100, 80, shift)
        self.middle_event(QtCore.QEvent.MouseMove, 102, 81, shift)
        self.assertEqual(tuple(before), camera.GetPosition())
        self.middle_event(QtCore.QEvent.MouseMove, 162, 118, shift)
        self.middle_event(QtCore.QEvent.MouseButtonRelease, 162, 118, shift)
        self.assertFalse(np.allclose(camera.GetPosition(), before))
        np.testing.assert_array_equal(nav.orbit_center, center)
        self.assertAlmostEqual(np.linalg.norm(before-center), np.linalg.norm(np.asarray(camera.GetPosition())-center))
        self.assertEqual(right_before, self.scene.cameras['right'].GetPosition())
        self.widget.render.assert_called_once()

    def test_pivot_click_cancel_and_precedence(self):
        nav, actor = self.navigation_with_body()
        button, shift = QtCore.Qt.MiddleButton, QtCore.Qt.ShiftModifier
        point = QtCore.QPoint(150, 100)
        nav.set_orbit_center((1., 1., 1.))
        for blocker in ('blank', 'hidden', 'command', 'sketch', 'ctrl', 'left', 'escape', 'ungrab', 'pane'):
            with self.subTest(blocker=blocker):
                self.scene.activate('top')
                actor.SetVisibility(blocker != 'hidden')
                self.command_active = blocker == 'command'
                nav.manager.sketch_editing = blocker == 'sketch'
                if blocker in ('escape', 'ungrab', 'pane'):
                    QtTest.QTest.mousePress(self.widget, button, shift, point)
                    if blocker == 'escape':
                        self.assertTrue(nav.cancel_pivot_click())
                    elif blocker == 'ungrab':
                        self.app.sendEvent(self.widget, QtCore.QEvent(QtCore.QEvent.UngrabMouse))
                    else:
                        self.scene.activate('front')
                    QtTest.QTest.mouseRelease(self.widget, button, shift, point)
                else:
                    QtTest.QTest.mouseClick(self.widget,
                        QtCore.Qt.LeftButton if blocker == 'left' else button,
                        shift | QtCore.Qt.ControlModifier if blocker == 'ctrl' else shift,
                        QtCore.QPoint(20, 20) if blocker == 'blank' else point)
                np.testing.assert_array_equal(nav.orbit_center, (1., 1., 1.))
        nav.manager.status_callback.assert_not_called()
        self.widget.render.assert_not_called()

    def middle_event(self, kind, x, y, modifiers):
        point = QtCore.QPointF(x, y)
        middle, none = QtCore.Qt.MiddleButton, QtCore.Qt.NoButton
        self.app.sendEvent(self.widget, QtGui.QMouseEvent(kind, point, point,
            none if kind == QtCore.QEvent.MouseMove else middle,
            none if kind == QtCore.QEvent.MouseButtonRelease else middle, modifiers))

    def test_navigation_filter_ignores_qt_callbacks_without_python_state(self):
        # A QObject can still be alive in Qt after its Python state is gone.
        # Drive the virtual override using a real native filter, without
        # depending on the interpreter's nondeterministic finalization order.
        widget = self.widget
        nav = MouseNavigation.__new__(MouseNavigation)
        QtCore.QObject.__init__(nav, widget)
        event = QtCore.QEvent(QtCore.QEvent.WindowDeactivate)
        widget.installEventFilter(nav)
        try:
            previous_hook, failures = sys.excepthook, []
            sys.excepthook = lambda *error: failures.append(error)
            try:
                self.app.sendEvent(widget, event)
                self.assertEqual(failures, [])
            finally:
                sys.excepthook = previous_hook
        finally:
            widget.removeEventFilter(nav)
            nav.deleteLater()
            QtCore.QCoreApplication.sendPostedEvents(nav, QtCore.QEvent.DeferredDelete)

    def test_layout_rectangles_cover_odd_canvas_without_gaps(self):
        size = QtCore.QSize(57, 57)
        top = logical_pane_rect((0., .5, .5, 1.), size)
        model = logical_pane_rect((.5, .5, 1., 1.), size)
        front = logical_pane_rect((0., 0., .5, .5), size)
        self.assertEqual(top.right() + 1, model.left())
        self.assertEqual(top.bottom() + 1, front.top())
        self.assertEqual(model.right(), 56)
        self.assertEqual(front.bottom(), 56)

    @staticmethod
    def mouse_press(x, y):
        point = QtCore.QPointF(x, y)
        return QtGui.QMouseEvent(QtCore.QEvent.MouseButtonPress, point, point,
                                 QtCore.Qt.LeftButton, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier)

    def press(self, x, y):
        self.app.sendEvent(self.widget, self.mouse_press(x, y))


if __name__ == '__main__':
    unittest.main()
