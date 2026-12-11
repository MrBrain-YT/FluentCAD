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

    def test_marquee_composites_one_translucent_window_with_crisp_border(self):
        viewport = self.viewport()
        viewport.show()
        manager = SimpleNamespace(scene_selection_enabled=lambda: True, clear_scene_hover=Mock(),
                                  selection_shape='window', sketch_point_drag_at=lambda _: False,
                                  select_scene_rectangle=Mock())
        gesture = SceneSelectionGesture(viewport, manager)
        self.send(viewport, QtCore.QEvent.MouseButtonPress, (40, 35))
        self.send(viewport, QtCore.QEvent.MouseMove, (210, 160))
        marquee = gesture.marquee
        self.assertTrue(marquee.isVisible())
        self.assertTrue(marquee.isWindow())
        self.assertTrue(marquee.windowFlags() & QtCore.Qt.WindowTransparentForInput)
        self.assertTrue(marquee.testAttribute(QtCore.Qt.WA_TranslucentBackground))

        # Grow, then shrink. Interior pixels must retain the original alpha;
        # the previous boundary lies inside/outside the new separate surface.
        for point in ((340, 250), (190, 130), (310, 220)):
            self.send(viewport, QtCore.QEvent.MouseMove, point)
            self.app.processEvents()
            region = QtCore.QRect(QtCore.QPoint(40, 35), QtCore.QPoint(*point))
            self.assertEqual(marquee.geometry().size(), region.size())
            self.assertEqual(marquee.pos(), viewport.mapToGlobal(region.topLeft()))
            pixels = marquee.grab().toImage()
            dpr = pixels.devicePixelRatio()
            interior = pixels.pixelColor(round(85 * dpr), round(60 * dpr))
            self.assertEqual(interior.alpha(), marquee.FILL.alpha())
            self.assertGreater(interior.blue(), interior.red())
            border = pixels.pixelColor(round(85 * dpr), 0)
            self.assertEqual(border, marquee.BORDER)

        self.send(viewport, QtCore.QEvent.MouseButtonRelease, (310, 220))
        self.assertTrue(marquee.isHidden())
        manager.select_scene_rectangle.assert_called_once()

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

    def test_paint_previews_incrementally_and_commits_on_release(self):
        viewport = self.viewport()
        viewport.mousePressEvent = Mock()
        manager = SimpleNamespace(scene_selection_enabled=lambda: True, clear_scene_hover=Mock(),
                                  selection_shape='paint', sketch_point_drag_at=Mock(return_value=True),
                                  clear_scene_paint_preview=Mock(), preview_scene_paint_targets=Mock(),
                                  select_scene_paint_targets=Mock(),
                                  pick_scene_paint_targets=Mock(side_effect=lambda samples: {
                                      ('face', int(x >= 75)): None for x, _ in samples}))
        SceneSelectionGesture(viewport, manager)
        ctrl = QtCore.Qt.ControlModifier
        self.send(viewport, QtCore.QEvent.MouseButtonPress, (40, 100), ctrl)
        self.send(viewport, QtCore.QEvent.MouseMove, (70, 100), ctrl)
        manager.preview_scene_paint_targets.assert_called_once_with({('face', 0): None})
        manager.select_scene_paint_targets.assert_not_called()
        self.send(viewport, QtCore.QEvent.MouseMove, (80, 100), ctrl)
        self.send(viewport, QtCore.QEvent.MouseMove, (70, 100), ctrl)
        self.send(viewport, QtCore.QEvent.MouseButtonRelease, (82, 100), ctrl)
        manager.sketch_point_drag_at.assert_not_called()
        viewport.mousePressEvent.assert_not_called()
        all_samples = [point for call in manager.pick_scene_paint_targets.call_args_list for point in call.args[0]]
        self.assertEqual(len(all_samples), len(set(all_samples)))
        self.assertEqual(all_samples[0], (40, 199))
        self.assertEqual(all_samples[-1], (82, 199))
        self.assertGreater(len(all_samples), 10)
        self.assertEqual(manager.preview_scene_paint_targets.call_count, 2)
        manager.clear_scene_paint_preview.assert_called_once_with(render=False)
        manager.select_scene_paint_targets.assert_called_once_with(
            (('face', 0), ('face', 1)), extend=True, toggle=True)

    def test_paint_cancel_discards_preview_without_committing(self):
        viewport = self.viewport()
        manager = SimpleNamespace(scene_selection_enabled=lambda: True, clear_scene_hover=Mock(),
                                  selection_shape='paint', clear_scene_paint_preview=Mock(),
                                  preview_scene_paint_targets=Mock(), select_scene_paint_targets=Mock(),
                                  pick_scene_paint_targets=Mock(return_value={('face', 6): None}))
        gesture = SceneSelectionGesture(viewport, manager)
        self.send(viewport, QtCore.QEvent.MouseButtonPress, (40, 100))
        self.send(viewport, QtCore.QEvent.MouseMove, (80, 100))
        manager.preview_scene_paint_targets.assert_called_once()
        self.assertTrue(gesture.cancel())
        self.send(viewport, QtCore.QEvent.MouseButtonRelease, (80, 100))
        manager.clear_scene_paint_preview.assert_called_once_with(render=True)
        manager.select_scene_paint_targets.assert_not_called()

    def test_painted_targets_toggle_once_and_restore_pointer(self):
        manager = ActionManager(None)
        interactor = vtk.vtkRenderWindowInteractor()
        interactor.SetEventPosition(95, 92)
        manager.plotter = SimpleNamespace(iren=SimpleNamespace(interactor=interactor), render=Mock())
        manager.highlight_renderer = vtk.vtkRenderer()
        manager._pick_scene_target = lambda: ('face', 1 if interactor.GetEventPosition()[0] < 20 else 2)
        manager._face_mesh = Mock(return_value=pv.Sphere())
        manager._refresh_profile_selection = Mock()
        manager._highlight_selected_faces = Mock()
        manager.redraw_selected_edges = Mock()
        manager.selected_face_ids = {1, 3}
        targets = manager.pick_scene_paint_targets([(10, 0), (11, 0), (21, 0), (22, 0)])
        self.assertEqual(interactor.GetEventPosition(), (95, 92))
        manager.preview_scene_paint_targets(targets)
        self.assertEqual(manager.selected_face_ids, {1, 3})
        self.assertEqual(manager.highlight_renderer.GetActors().GetNumberOfItems(), 1)
        manager._face_mesh.assert_called_once_with({1, 2})
        manager.preview_scene_paint_targets([('face', 2)])
        self.assertEqual(manager.highlight_renderer.GetActors().GetNumberOfItems(), 1)
        manager.clear_scene_paint_preview(render=False)
        self.assertEqual(manager.highlight_renderer.GetActors().GetNumberOfItems(), 0)
        manager.select_scene_paint_targets(targets, extend=True, toggle=True)
        self.assertEqual(manager.selected_face_ids, {2, 3})
        self.assertEqual(manager.plotter.render.call_count, 2)

    def test_paint_sketch_link_previews_without_modifying_selection(self):
        manager = ActionManager(None)
        interactor = vtk.vtkRenderWindowInteractor()
        manager.plotter = SimpleNamespace(iren=SimpleNamespace(interactor=interactor), render=Mock())
        manager.highlight_renderer = vtk.vtkRenderer()
        manager.sketch_editing = True
        manager.history_edit_id = 'active-sketch'
        manager._prepare_sketch_selection = Mock(return_value=True)
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(pv.Line((0, 0, 0), (1, 0, 0)))
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        manager.history_link_actors[actor] = ('linked-edge', (1., 1., 1.))
        manager._pick_history_selection = Mock(return_value=('reference', actor))
        manager._apply_history_selection_hits = Mock()
        targets = manager.pick_scene_paint_targets([(30, 30)])
        self.assertEqual(set(targets), {('link', 'linked-edge')})
        self.assertTrue(manager._pick_history_selection.call_args.kwargs['filtered'])
        manager.preview_scene_paint_targets(targets)
        self.assertEqual(manager.highlight_renderer.GetActors().GetNumberOfItems(), 1)
        manager._apply_history_selection_hits.assert_not_called()
        manager.clear_scene_paint_preview(render=False)
        manager.select_scene_paint_targets(targets, extend=True)
        manager._apply_history_selection_hits.assert_called_once_with(targets, True, toggle=False)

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
