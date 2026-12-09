"""Look At targets for oblique faces, construction, and straight model edges."""

import os
from pathlib import Path
import sys
import unittest

import numpy as np
from PySide6 import QtWidgets
from build123d import Box, Cylinder, Rot
import pyvista as pv

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.ActionManager import ActionManager
from UI.model.look_at import LookTarget


class LookAtTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_face_normal_and_camera_up_remain_perpendicular(self):
        shape = Rot(25, 30, 45) * Box(3, 5, 7)
        face = shape.faces()[0]
        target = LookTarget.from_face(face)
        normal, up = target.camera_axes()
        np.testing.assert_allclose(normal, tuple(face.normal_at()), atol=1e-8)
        np.testing.assert_allclose(target.center, tuple(face.center()), atol=1e-8)
        self.assertAlmostEqual(np.dot(normal, up), 0.)
        self.assertAlmostEqual(np.linalg.norm(up), 1.)

    def test_end_on_camera_still_gets_stable_horizontal_edge(self):
        for view in ((1., 0., 0.), (0., -1., 3.)):
            with self.subTest(view=view):
                target = LookTarget.from_line((1., 0., 0.), (0., 0., 0.), (2., 0., 0.), view)
                normal, up = target.camera_axes()
                np.testing.assert_allclose(np.cross(up, normal), [1., 0., 0.], atol=1e-8)
                self.assertAlmostEqual(normal[0], 0.)
                self.assertAlmostEqual(up[0], 0.)
        self.assertIsNone(LookTarget.from_line((0., 0., 0.), (0., 0., 0.), (0., 0., 0.), (1., 2., 3.)))

    def test_preselection_accepts_a_single_straight_edge_not_a_circle(self):
        manager = ActionManager(None)
        manager.current_part = Box(5, 4, 2)
        manager.selected_edge_indices = {0}
        target = manager.look_at_selection_target((1., 1., 1.))
        edge = manager.current_part.edges()[0]
        np.testing.assert_allclose(target.center, tuple(edge.center()), atol=1e-8)
        manager.selected_edge_indices = {0, 1}
        self.assertIsNone(manager.look_at_selection_target((1., 1., 1.)))
        manager.current_part = Cylinder(4, 9)
        manager.selected_edge_indices = {next(i for i, edge in enumerate(manager.current_part.edges())
                                              if edge.geom_type.name == 'CIRCLE')}
        self.assertIsNone(manager.look_at_selection_target((1., 1., 1.)))

    def test_click_picks_an_origin_plane_only_when_visible(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.show_origin_planes(visible=False, render=False)
        plane = plotter.actors['helper_XY']
        manager.object_visibility.set(plane, 'origin', True)
        camera = plotter.camera
        camera.SetPosition(.37, .37, 5.)
        camera.SetFocalPoint(.37, .37, 0.)
        camera.SetViewUp(0., 1., 0.)
        camera.SetParallelProjection(True)
        camera.SetParallelScale(1.)
        manager.refresh_camera_clipping()
        plotter.renderer.SetWorldPoint(.37, .37, 0., 1.)
        plotter.renderer.WorldToDisplay()
        pixel = plotter.renderer.GetDisplayPoint()[:2]
        target = manager.look_at_target_at_pixel(pixel)
        self.assertEqual(target.center, (0., 0., 0.))
        self.assertEqual(target.normal, (0, 0, 1))
        manager.set_hidden_object_categories(['origin'])
        self.assertIsNone(manager.look_at_target_at_pixel(pixel))
        self.assertTrue(manager.object_visibility.intent(plane))

    def test_click_reads_body_face_id_from_pick_mesh(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.display_result(Box(4, 4, 2))
        camera = plotter.camera
        camera.SetPosition(0., 0., 7.)
        camera.SetFocalPoint(0., 0., 0.)
        camera.SetViewUp(0., 1., 0.)
        camera.SetParallelProjection(True)
        camera.SetParallelScale(3.)
        manager.refresh_camera_clipping()
        plotter.renderer.SetWorldPoint(1., -1., 1., 1.)
        plotter.renderer.WorldToDisplay()
        target = manager.look_at_target_at_pixel(plotter.renderer.GetDisplayPoint()[:2])
        np.testing.assert_allclose(target.normal, (0., 0., 1.), atol=1e-8)
        np.testing.assert_allclose(target.center, (0., 0., 1.), atol=1e-8)


if __name__ == '__main__':
    unittest.main()
