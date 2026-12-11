"""Opt-in navigation adaptation uses VTK render pressure, never idle quality."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from time import perf_counter, sleep
from types import SimpleNamespace
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from PySide6 import QtCore, QtGui, QtWidgets
import vtk

from UI.main.graphics_menu import GraphicsMenu
from UI.main.mouse_navigation import MouseNavigation
from UI.main.preferences import preference_values
from UI.model.adaptive_graphics import InteractiveGraphics


class AdaptiveNavigationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_sustained_pressure_hysteresis_no_idle_read_and_restore_actual_baseline(self):
        window, renderer = vtk.vtkRenderWindow(), vtk.vtkRenderer()
        now = 0.
        controller = InteractiveGraphics(clock=lambda: now)
        renderer.SetUseFXAA(True)

        def frame(duration):
            nonlocal now
            def draw():
                nonlocal now
                window.InvokeEvent('StartEvent')
                now += duration
                window.InvokeEvent('EndEvent')
            controller.draw(window, renderer, draw)

        frame(.100)
        self.assertTrue(renderer.GetUseFXAA())  # opt-in
        controller.enabled = True
        for seconds in (.037, .036, .007, .040, .030):
            frame(seconds)
            self.assertTrue(renderer.GetUseFXAA())
        controller.draw(window, renderer, lambda: None)  # no completed VTK frame
        self.assertTrue(renderer.GetUseFXAA())
        frame(.034)
        self.assertFalse(renderer.GetUseFXAA())
        for _ in range(10):
            frame(.003)
        self.assertFalse(renderer.GetUseFXAA())  # latch until release
        self.assertTrue(controller.end())
        self.assertTrue(renderer.GetUseFXAA())
        frame(.034)
        self.assertTrue(renderer.GetUseFXAA())
        self.assertFalse(controller.end())
        renderer.SetUseFXAA(False)
        for _ in range(4):
            frame(.100)
        self.assertFalse(controller.end())
        self.assertFalse(renderer.GetUseFXAA())  # respect explicit user choice

    def test_real_vtk_render_pressure_from_qt_drag_and_exact_release(self):
        # As with the native timing suite, give the VTK render window an
        # independent QApplication/driver lifetime.
        result = subprocess.run(
            [sys.executable, '-X', 'faulthandler', str(Path(__file__).resolve()),
             'AdaptiveNavigationTest._check_native_render_pressure'],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def _check_native_render_pressure(self):
        frame = QtWidgets.QWidget()
        self.addCleanup(frame.close)
        viewport = QtWidgets.QWidget(frame)
        viewport.resize(360, 260)
        window = viewport.ren_win = vtk.vtkRenderWindow()
        window.SetOffScreenRendering(1)
        self.addCleanup(window.Finalize)
        window.SetSize(360, 260)
        renderer = viewport.renderer = vtk.vtkRenderer()
        window.AddRenderer(renderer)
        viewport.camera = renderer.GetActiveCamera()
        viewport.camera.SetPosition(10, -20, 30)
        viewport.camera.SetFocalPoint(0, 0, 0)
        viewport.camera.ParallelProjectionOn()
        viewport.camera.SetParallelScale(20)
        cube = vtk.vtkCubeSource()
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputConnection(cube.GetOutputPort())
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        renderer.AddActor(actor)
        viewport.actors = {'main_part': actor}
        viewport.render = window.Render
        window.Render()  # warm the actual backend before measuring
        manager = SimpleNamespace(sketch_editing=False, interaction_locked=False)
        navigation = MouseNavigation(viewport, manager)
        navigation.set_adaptive_graphics(True)
        renderer.SetUseFXAA(True)
        renderer.SetUseDepthPeeling(True)
        renderer.SetMaximumNumberOfPeels(24)
        state, samples = [], []
        start_time = 0.

        def capture_start(_caller, _event):
            nonlocal start_time
            start_time = perf_counter()
            state.append(bool(renderer.GetUseFXAA()))

        def capture_end(_caller, _event):
            samples.append(perf_counter() - start_time)

        window.AddObserver('StartEvent', capture_start, .5)
        window.AddObserver('StartEvent', lambda *_: sleep(.034), -.5)
        window.AddObserver('EndEvent', capture_end, -.5)
        kinds = QtCore.QEvent
        middle, none = QtCore.Qt.MiddleButton, QtCore.Qt.NoButton

        def send(kind, x, button, buttons):
            p = QtCore.QPointF(x, 110)
            event = QtGui.QMouseEvent(kind, p, p, button, buttons, QtCore.Qt.NoModifier)
            self.app.sendEvent(viewport, event)

        def move(x):
            send(kinds.MouseMove, x, none, middle)
            navigation._flush_frame()

        send(kinds.MouseButtonPress, 100, middle, middle)
        for x in (104, 108, 112, 116):
            move(x)
        self.assertEqual(state, [True, True, True, False])
        self.assertTrue(all(seconds >= .028 for seconds in samples))
        self.assertTrue(renderer.GetUseDepthPeeling())
        self.assertEqual(renderer.GetMaximumNumberOfPeels(), 24)
        self.assertIs(actor.GetMapper(), mapper)
        self.assertIs(renderer.GetActiveCamera(), viewport.camera)
        picker = vtk.vtkCellPicker()
        def pick_center():
            renderer.SetWorldPoint(0., 0., 0., 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            self.assertTrue(picker.Pick(x, y, 0., renderer))
            return picker.GetCellId(), picker.GetPickPosition()
        low_quality_pick = pick_center()
        send(kinds.MouseButtonRelease, 116, middle, none)
        self.assertTrue(renderer.GetUseFXAA())
        self.assertEqual(state[-1], True)  # full-quality frame submitted immediately
        self.assertFalse(navigation._frame_timer.isActive())
        self.assertEqual(pick_center(), low_quality_pick)

        send(kinds.MouseButtonPress, 100, middle, middle)
        for x in (104, 108, 112):
            move(x)
        self.assertFalse(renderer.GetUseFXAA())
        self.app.sendEvent(frame, QtCore.QEvent(kinds.WindowDeactivate))
        self.assertTrue(renderer.GetUseFXAA())
        self.assertIsNone(navigation.previous)

    def test_authoritative_graphics_options_remain_unchanged_during_override_and_new_preset_wins(self):
        widget = QtWidgets.QWidget()
        self.addCleanup(widget.close)
        renderer = vtk.vtkRenderer()
        window = vtk.vtkRenderWindow()
        window.AddRenderer(renderer)
        widget.ren_win, widget.renderer, widget.render = window, renderer, lambda: None
        widget.actors = {}
        widget.camera = renderer.GetActiveCamera()
        nav = MouseNavigation(widget, SimpleNamespace(sketch_editing=False, interaction_locked=False))
        with tempfile.TemporaryDirectory() as folder:
            settings = QtCore.QSettings(str(Path(folder) / 'adaptive.ini'), QtCore.QSettings.IniFormat)
            self.assertFalse(preference_values(settings)['adaptive_navigation_graphics'])
            settings.setValue('preferences/adaptive_navigation_graphics', True)
            owner = SimpleNamespace(plotter=widget, mouse_navigation=nav, settings=settings,
                                    preferences=preference_values(settings))
            menu = QtWidgets.QMenu(widget)
            graphics = GraphicsMenu(owner, menu, menu.addAction('Fit'))
            graphics.apply_preferences()
            self.assertTrue(nav.adaptive_graphics.enabled)
            nav.adaptive_graphics._clock = iter((0., .05, .10, .15, .20, .25)).__next__
            for _ in range(3):
                nav.adaptive_graphics.draw(window, renderer, lambda: (
                    window.InvokeEvent('StartEvent'), window.InvokeEvent('EndEvent')))
            self.assertFalse(renderer.GetUseFXAA())
            graphics.sync()
            self.assertTrue(graphics.effects['edges'].isChecked())
            self.assertTrue(owner.preferences['edges'])
            self.assertIsNone(settings.value('preferences/edges'))
            graphics.choose('Performance')
            nav.finish_adaptive_navigation()
            self.assertFalse(renderer.GetUseFXAA())  # do not resurrect the old preset
            self.assertTrue(preference_values(settings)['adaptive_navigation_graphics'])
            self.assertFalse(preference_values(settings)['edges'])


if __name__ == '__main__':
    unittest.main()
