"""Native-viewport correctness for the accelerated preview and unchanged commits."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import build123d as cad
import numpy as np
import pyvista as pv
from vtkmodules.vtkCommonDataModel import vtkPlane
from vtkmodules.vtkRenderingCore import vtkCellPicker

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.mouse_navigation import MouseNavigation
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

    def test_dense_multiface_mesh_shares_index_across_camera_and_selection(self):
        p, m = self.plotter, self.manager
        # A miss in the gap still intersects the actor bounds. Repeating the
        # fallback linear pick there would stall the next navigation event.
        panels = []
        for i, x in enumerate((-4., 4.)):
            panel = pv.Plane(center=(x, 0., 0.), i_size=6., j_size=9.,
                             i_resolution=180, j_resolution=160).triangulate()
            panel.cell_data['face_id'] = np.full(panel.n_cells, i, dtype=np.int32)
            panels.append(panel)
        mesh = pv.merge(panels, merge_points=False)
        with patch('UI.model.ActionManager.b123d_to_pro_mesh', return_value=mesh):
            m.display_result(cad.Box(14., 9., 1.))
        self.aim()
        actor = p.actors['main_part']
        self.assertEqual(len(m._hover_locators._data), 1)
        self.assertIs(m._pick_part, m.current_part)
        nav = SimpleNamespace(viewport=p, manager=m, picker=vtkCellPicker(), _body_actor=lambda: actor)
        nav.picker.PickFromListOn()
        with (patch('UI.model.cad_pick_locator.vtkStaticCellLocator', side_effect=AssertionError('rebuild')),
              patch.object(m._hover_locators, 'bind', wraps=m._hover_locators.bind) as bind):
            for parallel in (True, False):
                p.camera.parallel_projection = parallel
                p.reset_camera_clipping_range()
                for x, expected in ((-4.1, 0), (0., -1), (3.9, 1)):
                    self.move((x, .3, 0.))
                    previous = m.cell_picker.GetPickPosition()
                    with patch.object(m, '_get_face_under_mouse', side_effect=AssertionError('fallback')):
                        self.assertEqual(m._face_for_hover(actor), expected)
                    self.assertEqual(m.cell_picker.GetPickPosition(), previous)
                    self.assertEqual(m._get_face_under_mouse()[0], expected)
                    anchor = MouseNavigation._body_at(nav, p.iren.get_event_position())
                    self.assertEqual([call.args[0] for call in bind.call_args_list],
                                     [m._hover_cell_picker, m.cell_picker, nav.picker])
                    bind.reset_mock()
                    if expected < 0:
                        self.assertIsNone(anchor)
                    else:
                        np.testing.assert_allclose(anchor, m.cell_picker.GetPickPosition(), atol=1e-8)
                        self.assertAlmostEqual(anchor[2], 0.)
            plane = vtkPlane()
            plane.SetNormal(-1., 0., 0.)
            actor.GetMapper().AddClippingPlane(plane)
            self.assertEqual(m._face_for_hover(actor), -1)
            self.assertEqual(m._get_face_under_mouse()[0], -1)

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
