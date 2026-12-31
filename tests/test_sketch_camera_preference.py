"""Automatic sketch orientation is optional; explicit Look At is independent."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pyvista as pv
from PySide6 import QtCore

from UI.main.preferences import preference_values
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


class SketchCameraPreferenceTest(unittest.TestCase):
    def make_view(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        plotter.camera.position = (8, -9, 10)
        plotter.camera.focal_point = (0, 0, 0)
        plotter.camera.up = (0, 0, 1)
        plotter.disable_parallel_projection()
        return manager

    @staticmethod
    def pose(camera):
        return camera.position, camera.focal_point, camera.up, bool(camera.GetParallelProjection())

    def assertAligned(self, manager):
        camera = manager.plotter.camera
        vector = np.subtract(camera.position, camera.focal_point)
        np.testing.assert_allclose(vector / np.linalg.norm(vector), manager.active_normal, atol=1e-8)
        self.assertTrue(camera.GetParallelProjection())

    def test_edit_offset_profile_frames_curves_instead_of_world_axes(self):
        plane = Feature.create('Plane', 'datum_plane', {'origin': [420, -180, -7.5]})
        sketch = Feature.create('Plate', 'planar_sketch', {
            'points': {'a': [-45, -30], 'b': [45, -30], 'c': [45, 30], 'd': [-45, 30]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']},
                         {'type': 'circle', 'center': [-20, 0], 'radius': 16}],
        }, plane.id)
        pad = Feature.create('Pad', 'extrude', {'distance': 15, 'along_sketch_normal': True}, sketch.id)
        for grid in (False, True):
            with self.subTest(grid=grid):
                manager = self.make_view()
                manager.plotter.add_axes_at_origin()
                manager.install_parametric_graph(FeatureGraph([plane, sketch, pad]), reset_history=True)
                manager.grid_visible = grid
                manager.start_history_sketch(sketch.id)
                self.assertAligned(manager)
                camera = manager.plotter.camera
                np.testing.assert_allclose(camera.focal_point, [420, -180, -7.5], atol=1e-3)
                # The profile must actually be on screen and inside the depth range.
                renderer = manager.plotter.renderer
                for x, y in ((375, -210), (465, -150)):
                    renderer.SetWorldPoint(x, y, -7.5, 1)
                    renderer.WorldToDisplay()
                    px, py, z = renderer.GetDisplayPoint()
                    self.assertTrue(0 < px < 600 and 0 < py < 450 and 0 < z < 1, (px, py, z))
                self.assertLess(camera.parallel_scale, 75)
                camera.parallel_scale = 15
                manager.render_history_sketch()
                self.assertAlmostEqual(camera.parallel_scale, 15)

    def test_new_sketch_respects_saved_auto_look_at_toggle_and_manual_look_at(self):
        with TemporaryDirectory() as directory:
            settings = QtCore.QSettings(str(Path(directory) / 'prefs.ini'), QtCore.QSettings.IniFormat)
            self.assertTrue(preference_values(settings)['auto_look_at_sketch'])
            settings.setValue('preferences/auto_look_at_sketch', False)
            settings.sync()
            reopened = QtCore.QSettings(settings.fileName(), QtCore.QSettings.IniFormat)
            manager = self.make_view()
            manager.auto_look_at_sketch = preference_values(reopened)['auto_look_at_sketch']
            self.assertFalse(manager.auto_look_at_sketch)
            old_pose = self.pose(manager.plotter.camera)
            manager._start_sketch(np.array([0., 0., 1.]), np.zeros(3))
            self.assertTrue(manager.sketch_editing)
            self.assertEqual(self.pose(manager.plotter.camera), old_pose)
            manager.align_camera_to_normal(manager.active_normal)
            self.assertAligned(manager)

    def test_blank_offset_plane_is_visible_before_first_point_even_without_grid(self):
        manager = self.make_view()
        manager.plotter.add_axes_at_origin()
        manager.grid_visible = False
        origin = np.asarray([120., -75., -180.])
        manager._start_sketch(np.array([0., 0., 1.]), origin)
        camera = manager.plotter.camera
        np.testing.assert_allclose(camera.focal_point, origin)
        near, far = camera.clipping_range
        self.assertLess(near, camera.distance)
        self.assertGreater(far, camera.distance)

    def test_wide_sketch_grid_covers_the_view_and_preserves_snap_when_zoomed_out(self):
        manager = self.make_view()
        manager.plotter.window_size = (1500, 400)
        manager._start_sketch(np.array([0., 0., 1.]), np.zeros(3))
        manager.grid_step = 1.
        for scale in (35., 1250.):
            with self.subTest(scale=scale):
                manager.plotter.camera.parallel_scale = scale
                manager.update_grid_lod()
                mesh = manager.plotter.actors['sketch_grid'].mapper.dataset
                self.assertGreaterEqual(mesh.bounds.x_max, scale * 1500 / 400)
                self.assertLessEqual(mesh.n_lines, 1002)
                np.testing.assert_allclose(mesh.points, np.round(mesh.points))
                snapped, _ = manager.get_snapped_pos(np.array([4.01, 3.02, 0.]))
                np.testing.assert_allclose(snapped, (4., 3., 0.))

    def test_edit_existing_sketch_preserves_perspective_when_off_and_aligns_when_on(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [2, 1]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
        }, plane.id)
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                manager = self.make_view()
                manager.parametric_graph = FeatureGraph([plane, sketch])
                manager.auto_look_at_sketch = enabled
                old_pose = self.pose(manager.plotter.camera)
                manager.start_history_sketch(sketch.id)
                self.assertEqual(manager.history_edit_id, sketch.id)
                if enabled:
                    self.assertAligned(manager)
                else:
                    self.assertEqual(self.pose(manager.plotter.camera), old_pose)
