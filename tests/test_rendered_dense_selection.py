"""Native-viewport correctness for the accelerated preview and unchanged commits."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import build123d as cad
import pyvista as pv
from vtkmodules.vtkCommonDataModel import vtkPlane

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.ActionManager import ActionManager
from UI.model.multi_view_scene import MultiViewScene


class DenseSelectionTest(unittest.TestCase):
    def setUp(self):
        plotter = self.plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = self.manager = ActionManager(plotter)
        self.sphere = cad.Sphere(7.)
        manager._restore_result(self.sphere)
        manager.scene_priority = 'face'
        manager.scene_filters = {'face'}
        self.aim()
        plotter.show(auto_close=False)
        self.assertGreater(plotter.actors['main_part'].mapper.dataset.n_cells, 4096)

    def aim(self):
        self.plotter.camera.position = (0., 0., 24.)
        self.plotter.camera.focal_point = (0., 0., 0.)
        self.plotter.camera.up = (0., 1., 0.)
        self.plotter.camera.parallel_projection = True
        self.plotter.camera.parallel_scale = 12.
        self.plotter.reset_camera_clipping_range()

    def move(self, point):
        renderer = self.plotter.renderer
        renderer.SetWorldPoint(*point, 1.)
        renderer.WorldToDisplay()
        x, y = renderer.GetDisplayPoint()[:2]
        self.plotter.iren.interactor.SetEventPosition(round(x), round(y))

    def test_fast_preview_does_not_change_precision_picker_or_selected_face(self):
        m = self.manager
        self.move((-.4, -1.7, 0.))
        commit = m._pick_scene_target()
        point = m.cell_picker.GetPickPosition()
        self.move((2.1, 1.4, 0.))
        with patch.object(m, '_get_face_under_mouse', wraps=m._get_face_under_mouse) as original:
            self.assertEqual(m._pick_scene_target(hover=True), commit)
            original.assert_not_called()
            self.assertEqual(m.cell_picker.GetPickPosition(), point)
            m._on_click()
            original.assert_called_once()
        self.assertEqual(m.selected_face_ids, {0})

    def test_miss_multiple_faces_and_clipping_keep_baseline(self):
        m = self.manager
        self.move((8.5, 0., 0.))
        with patch.object(m, '_get_face_under_mouse', wraps=m._get_face_under_mouse) as original:
            self.assertIsNone(m._pick_scene_target(hover=True))
            original.assert_called_once()
        self.move((0., 0., 0.))
        plane = vtkPlane()
        plane.SetOrigin(0., 0., 9.)
        plane.SetNormal(0., 0., 1.)
        self.plotter.actors['main_part'].GetMapper().AddClippingPlane(plane)
        with patch.object(m, '_get_face_under_mouse', wraps=m._get_face_under_mouse) as original:
            m._pick_scene_target(hover=True)
            original.assert_called_once()
        m._restore_result(cad.Box(4., 4., 4.))
        self.aim()
        self.move((0., 0., 0.))
        with patch.object(m, '_get_face_under_mouse', wraps=m._get_face_under_mouse) as original:
            self.assertEqual(m._pick_scene_target(hover=True), m._pick_scene_target())
            self.assertEqual(original.call_count, 2)

    def test_four_panes_respect_active_camera_and_body_geometry_replacement(self):
        m = self.manager
        scene = MultiViewScene(self.plotter)
        self.addCleanup(scene.close)
        scene.set_layout('quad')
        for pane in ('right', 'top', 'model'):
            scene.activate(pane)
            self.move((0., 0., 0.))
            self.assertEqual(m._pick_scene_target(hover=True), m._pick_scene_target())
        self.assertTrue(m._hover_locators._data)
        m.display_result(cad.Sphere(5.))
        self.assertFalse(m._hover_locators._data)
        self.move((0., 0., 0.))
        self.assertEqual(m._pick_scene_target(hover=True), ('face', 0))
        self.assertEqual(m._pick_scene_target(), ('face', 0))

    def test_pick_face_cache_tracks_hidden_body_data(self):
        p, m = self.plotter, self.manager
        a, b = cad.Pos(-3., 0., 0.) * cad.Box(4., 5., 3.), cad.Pos(3., 0., 0.) * cad.Sphere(2.)
        m.display_result(cad.Part([a, b]))
        self.aim()
        self.move((-3., 0., 0.))
        hit = m._pick_scene_target()
        self.assertIsNotNone(hit)
        visible = p.actors['main_part'].mapper.dataset
        m._face_cache.extract(visible, [hit[1]])
        # Replace the mapper input exactly as body-visibility filtering does.
        remaining = m.solid_body_face_ids(1)
        hidden = m._face_cache.extract(visible, remaining)
        p.actors['main_part'].mapper.SetInputData(hidden)
        self.assertIsNone(m._pick_scene_target(hover=True))
        self.move((3., 0., 0.))
        self.assertEqual(m._pick_scene_target(hover=True), m._pick_scene_target())
        self.assertNotEqual(m._pick_scene_target()[1], hit[1])
