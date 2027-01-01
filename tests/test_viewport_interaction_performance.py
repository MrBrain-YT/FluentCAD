"""Preserve viewport results while skipping redundant work between frames."""
import os
from pathlib import Path
import subprocess
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtGui, QtWidgets
import vtk

from UI.main.mouse_navigation import MouseNavigation
from UI.model.ActionManager import ActionManager
from UI.model.edge_selection import ScreenEdgeCache, nearest_screen_polyline


class ViewportInteractionPerformanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def viewport(self, renderer_type=vtk.vtkRenderer):
        widget = QtWidgets.QWidget()
        self.addCleanup(widget.close)
        widget.resize(600, 400)
        widget.ren_win = vtk.vtkRenderWindow()
        widget.ren_win.SetSize(600, 400)
        widget.renderer = renderer_type()
        widget.ren_win.AddRenderer(widget.renderer)
        widget.camera = widget.renderer.GetActiveCamera()
        widget.camera.SetPosition(10, -20, 30)
        widget.camera.SetFocalPoint(0, 0, 0)
        widget.camera.ParallelProjectionOn()
        widget.camera.SetParallelScale(20)
        widget.actors = {}
        widget.render = Mock()
        return widget

    def send(self, widget, kind, x, y, button, buttons):
        point = QtCore.QPointF(x, y)
        event = QtGui.QMouseEvent(kind, point, point, button, buttons, QtCore.Qt.NoModifier)
        self.app.sendEvent(widget, event)

    def test_drag_batches_render_submissions_but_keeps_all_camera_deltas(self):
        immediate, batched = self.viewport(), self.viewport()
        old = MouseNavigation(immediate, SimpleNamespace(sketch_editing=False))
        old._navigate = lambda operation, *args, **kwargs: operation(*args, **kwargs)
        new = MouseNavigation(batched, SimpleNamespace(sketch_editing=False))
        middle, none = QtCore.Qt.MiddleButton, QtCore.Qt.NoButton

        for widget in (immediate, batched):
            self.send(widget, QtCore.QEvent.MouseButtonPress, 100, 120, middle, middle)
            for i in range(1, 81):
                self.send(widget, QtCore.QEvent.MouseMove, 100 + i, 120 + i // 2, none, middle)
            self.send(widget, QtCore.QEvent.MouseButtonRelease, 180, 160, middle, none)

        self.assertEqual(immediate.render.call_count, 80)
        batched.render.assert_called_once()
        self.assertFalse(new._frame_timer.isActive())
        np.testing.assert_allclose(batched.camera.GetPosition(), immediate.camera.GetPosition(), atol=1e-12)
        np.testing.assert_allclose(batched.camera.GetFocalPoint(), immediate.camera.GetFocalPoint(), atol=1e-12)

    def run_in_fresh_app(self, scenario):
        # Standalone render-window fixtures must not share the event queue
        # or VTK lifetime with the suite's many embedded QtInteractor views.
        result = subprocess.run(
            [sys.executable, '-X', 'faulthandler', str(Path(__file__).resolve()),
             f'ViewportInteractionPerformanceTests.{scenario}'],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_event_loop_draws_pending_navigation_without_releasing_the_button(self):
        self.run_in_fresh_app('_check_navigation_timer')

    def _check_navigation_timer(self):
        viewport = self.viewport()
        navigation = MouseNavigation(viewport, SimpleNamespace(sketch_editing=False))
        middle, none = QtCore.Qt.MiddleButton, QtCore.Qt.NoButton
        self.send(viewport, QtCore.QEvent.MouseButtonPress, 90, 90, middle, middle)
        for i in range(1, 10):
            self.send(viewport, QtCore.QEvent.MouseMove, 90 + i, 90, none, middle)
        self.assertTrue(navigation._frame_timer.isActive())
        viewport.render.assert_not_called()
        # Wait only as long as needed for a real timer event, with a bound
        # for overloaded runners. Never release the mouse to force a draw.
        loop = QtCore.QEventLoop()
        viewport.render.side_effect = loop.quit
        watchdog = QtCore.QTimer()
        watchdog.setSingleShot(True)
        watchdog.timeout.connect(loop.quit)
        watchdog.start(1000)
        loop.exec()
        viewport.render.assert_called_once()
        self.assertIsNotNone(navigation.previous)

    def test_gestures_keep_exact_clip_and_cell_pick_before_next_frame(self):
        self.run_in_fresh_app('_check_gesture_clipping')

    def _check_gesture_clipping(self):
        class CountingRenderer(vtk.vtkRenderer):
            fits = 0

            def ComputeVisiblePropBounds(self):
                self.fits += 1
                return super().ComputeVisiblePropBounds()

        def setup(parallel, batch):
            view = self.viewport(renderer_type=CountingRenderer)
            view.camera.SetParallelProjection(parallel)
            view.camera.SetViewAngle(35)
            cube = vtk.vtkCubeSource()
            cube.SetXLength(7)
            cube.SetYLength(5)
            cube.SetZLength(9)
            mapper = vtk.vtkPolyDataMapper()
            mapper.SetInputConnection(cube.GetOutputPort())
            actor = vtk.vtkActor()
            actor.SetMapper(mapper)
            view.renderer.AddActor(actor)
            view.actors['main_part'] = actor
            picker = vtk.vtkCellPicker()
            picker.AddPickList(actor)
            picker.PickFromListOn()
            manager = ActionManager(None)
            manager.plotter = view
            observer = view.camera.AddObserver('ModifiedEvent', manager.refresh_camera_clipping)
            self.addCleanup(view.camera.RemoveObserver, observer)
            manager.refresh_camera_clipping()
            options = {'camera_edit': manager.defer_camera_clipping} if batch else {}
            return view, MouseNavigation(view, manager, **options), picker, view.renderer

        def pick(view, picker):
            view.renderer.SetWorldPoint(0., 0., 0., 1.)
            view.renderer.WorldToDisplay()
            x, y, _ = view.renderer.GetDisplayPoint()
            self.assertTrue(picker.Pick(x, y, 0., view.renderer))
            return picker.GetCellId(), picker.GetPickPosition()

        for parallel in (True, False):
            with self.subTest(parallel=parallel):
                before, immediate, old_picker, old_fits = setup(parallel, False)
                after, deferred, new_picker, new_fits = setup(parallel, True)
                motions = [('pan', (QtCore.QPointF(300, 200), QtCore.QPointF(306, 197))),
                           ('orbit', (QtCore.QPointF(8, -4),)),
                           ('zoom', (QtCore.QPointF(301, 198), 1.12))]
                for name, args in motions:
                    for nav, fits in ((immediate, old_fits), (deferred, new_fits)):
                        fits.fits = 0
                        nav._navigate(getattr(nav, name), *args)
                        self.assertTrue(nav._frame_timer.isActive())
                        # Do not let the next test pump an unrelated frame.
                        nav._frame_timer.stop()
                        nav.viewport.render.assert_not_called()
                    self.assertGreater(old_fits.fits, 1)
                    self.assertEqual(new_fits.fits, 1)
                    for method in ('GetPosition', 'GetFocalPoint', 'GetViewUp',
                                   'GetParallelScale', 'GetClippingRange'):
                        np.testing.assert_allclose(getattr(after.camera, method)(),
                                                   getattr(before.camera, method)(), atol=1e-10)
                    old_cell, old_point = pick(before, old_picker)
                    new_cell, new_point = pick(after, new_picker)
                    self.assertEqual(new_cell, old_cell)
                    np.testing.assert_allclose(new_point, old_point, atol=1e-10)

                # Edits outside a gesture must still update immediately.
                new_fits.fits = 0
                after.camera.Azimuth(5)
                self.assertEqual(new_fits.fits, 1)

    def test_projected_edge_cache_invalidates_for_camera_viewport_and_geometry(self):
        view = self.viewport()
        cache = ScreenEdgeCache(capacity=2)
        points = ((0., 0., 0.), (3., 1., 0.))
        part = object()
        cache.prepare(view.renderer, part)
        first = cache.project(view.renderer, 0, points)
        cache.prepare(view.renderer, part)
        self.assertIs(cache.project(view.renderer, 0, points), first)
        view.camera.Azimuth(20)
        cache.prepare(view.renderer, part)
        rotated = cache.project(view.renderer, 0, points)
        self.assertFalse(np.allclose(rotated, first))
        view.renderer.SetViewport(.5, 0., 1., 1.)
        cache.prepare(view.renderer, part)
        pane = cache.project(view.renderer, 0, points)
        self.assertFalse(np.allclose(rotated, pane))
        view.ren_win.SetSize(960, 600)
        cache.prepare(view.renderer, part)
        resized = cache.project(view.renderer, 0, points)
        self.assertFalse(np.allclose(pane, resized))
        cache.prepare(view.renderer, object())
        self.assertIsNot(cache.project(view.renderer, 0, points), resized)
        for edge in (1, 2):
            cache.project(view.renderer, edge, points)
        self.assertEqual(list(cache._samples), [1, 2])

    def test_batch_edge_projection_matches_vtk_in_split_and_perspective_views(self):
        view = self.viewport()
        view.ren_win.SetSize(721, 513)
        renderer = view.renderer
        view.camera.SetWindowCenter(.13, -.09)
        points = np.random.default_rng(42).normal(size=(127, 3))
        cache, part = ScreenEdgeCache(), object()
        for parallel in (True, False):
            view.camera.SetParallelProjection(parallel)
            for viewport in ((0., 0., 1., 1.), (.5, .5, 1., 1.)):
                renderer.SetViewport(*viewport)
                cache.prepare(renderer, part)
                projected = cache.project(renderer, 0, points)
                expected = []
                for point in points:
                    renderer.SetWorldPoint(*point, 1.)
                    renderer.WorldToDisplay()
                    expected.append(renderer.GetDisplayPoint()[:2])
                np.testing.assert_allclose(projected, expected, rtol=0., atol=1e-8)

    def test_constant_speed_edges_keep_arc_length_sampling_and_orientation(self):
        manager = ActionManager(None)
        arc = cad.Edge.make_circle(3., start_angle=28., end_angle=231.)
        manager._body_edges = [cad.Edge.make_line((1., 2., 3.), (0., -5., 8.)),
                               cad.Edge.make_circle(8.), arc, arc.reversed(),
                               cad.Edge.make_ellipse(5., 3.)]
        manager._edge_samples = {}
        for i, edge in enumerate(manager._body_edges):
            points = manager._edge_points(i)
            expected = [tuple(edge.position_at(t)) for t in np.linspace(0, 1, len(points))]
            np.testing.assert_allclose(points, expected, rtol=0., atol=1e-9)
            self.assertIs(points, manager._edge_points(i))

    def test_face_vertex_cache_keeps_world_coordinates_after_transform(self):
        manager = ActionManager(None)
        manager.current_part = cad.Pos(18., 5., -4.) * cad.Rot(20., 45., 0.) * cad.Box(7., 8., 4.)
        for i, face in enumerate(manager.current_part.faces()):
            _, points = manager._body_face_geometry(i)
            np.testing.assert_allclose(points, [tuple(v.center()) for v in face.vertices()], atol=1e-10)

    def test_many_edge_distances_keep_distinct_rails_and_do_not_join_gaps(self):
        lines = [(7, [(-6., 0.), (-6., 5.), (-6., 10.)]), (8, [(6., 10.), (6., 0.)]),
                 (9, [(2., np.nan), (0., 0.)]), (10, [(20., 0.), (20., 0.)])]
        self.assertIsNone(nearest_screen_polyline(lines, (0., 10.), 4.))
        self.assertIsNone(nearest_screen_polyline(lines, (0., 5.), 8., allow_face=True))
        self.assertEqual(nearest_screen_polyline(lines, (0., 5.), 8.), 7)
        self.assertEqual(nearest_screen_polyline(lines, (-4., 5.), 8., allow_face=True), 7)
        self.assertEqual(nearest_screen_polyline(lines, (20., 0.), 1.), 10)

    def test_sketch_grid_reuses_actor_and_skips_identical_extent(self):
        manager = ActionManager(None)
        manager.sketch_editing = True
        manager.active_center = np.asarray([1., 2., 3.])
        manager.u_axis = np.asarray([1., 0., 0.])
        manager.v_axis = np.asarray([0., 0., 1.])
        manager.active_normal = np.asarray([0., 1., 0.])
        camera = SimpleNamespace(parallel_scale=4., focal_point=(1., 2., 3.))
        actors = {}
        plotter = manager.plotter = SimpleNamespace(camera=camera, actors=actors, render=Mock())

        def add(grid, **options):
            actor = pv.Actor(mapper=pv.DataSetMapper(dataset=grid))
            actors[options['name']] = actor
            return actor

        plotter.add_mesh = Mock(side_effect=add)
        plotter.remove_actor = Mock(side_effect=lambda name, **_: actors.pop(name, None))
        manager.update_grid_lod(render=False)
        actor = actors['sketch_grid']
        initial = actor.mapper.dataset
        self.assertEqual(initial.n_lines, 42)
        np.testing.assert_allclose(initial.points[:4], [[-9, 2, -7], [-9, 2, 13],
                                                       [-9, 2, -7], [11, 2, -7]])
        for i in range(20):
            camera.focal_point = (1. + i / 100., 2., 3.)
            manager.update_grid_lod(render=False)
        self.assertIs(actor.mapper.dataset, initial)

        camera.focal_point = (3., 2., 3.)
        manager.update_grid_lod(render=False)
        self.assertIs(actors['sketch_grid'], actor)
        self.assertIsNot(actor.mapper.dataset, initial)
        self.assertTrue(actor.GetUseBounds())
        plotter.add_mesh.assert_called_once()
        plotter.render.assert_not_called()
        manager.set_grid_visible(False)
        plotter.remove_actor.assert_called_once_with('sketch_grid', render=True)


if __name__ == '__main__':
    unittest.main()
