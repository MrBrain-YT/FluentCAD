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
