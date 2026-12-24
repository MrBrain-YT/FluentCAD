"""Use an earlier named construction axis as the native 3D sketch X direction."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.inline_spatial_sketch import InlineSpatialSketch
from UI.main.shell_language import ShellLanguage
from UI.main.spatial_sketch_manipulator import SpatialHandle
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.spatial_axis_frame import drawing_frame_along_axis


def axis_feature(name, first, last):
    return Feature.create(name, 'datum_axis', {'method': 'two_points', 'references': [
        {'kind': 'coordinates', 'point': list(first)}, {'kind': 'coordinates', 'point': list(last)},
    ]})


class DrawingAxisFrameTest(unittest.TestCase):
    def test_roll_is_orthonormal_even_parallel_or_antiparallel_to_original_normal(self):
        for direction in ([0., 0., 1.], [0., 0., -1.], [0., 1.e-10, 1.], [3., -2., 4.]):
            with self.subTest(direction=direction):
                x, y, z = frame = drawing_frame_along_axis(direction, np.eye(3))
                np.testing.assert_allclose(x, direction / np.linalg.norm(direction))
                np.testing.assert_allclose(frame @ frame.T, np.eye(3), atol=1e-12)
                np.testing.assert_allclose(np.cross(x, y), z, atol=1e-12)
        np.testing.assert_allclose(drawing_frame_along_axis([0., 0., 1.], np.eye(3))[2], [1., 0., 0.])

    def test_invalid_frame_does_not_substitute_world_axes(self):
        for direction, frame in (([0., 0., 0.], np.eye(3)), ([np.nan, 0., 1.], np.eye(3)),
                                 ([1., 0., 0.], np.diag([1., 1., -1.]))):
            with self.subTest(direction=direction), self.assertRaisesRegex(ValueError, 'orientation'):
                drawing_frame_along_axis(direction, frame)


class DrawingAxisNativeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        plane = Feature.create('Original sketch plane', 'datum_plane', {
            'origin': [7., -4., 3.], 'normal': [0., .6, .8], 'x_dir': [1., 0., 0.],
        })
        other_plane = Feature.create('Reference plane', 'datum_plane', {'origin': [2., 3., 12.]})
        self.axis = axis_feature('Fixture rail', (20., -9., 7.), (27., -4., 16.))
        suppressed = replace(axis_feature('Hidden rail', (0., 0., 0.), (0., 1., 0.)), suppressed=True)
        self.sketch = Feature.create('Original 2D and 3D geometry', 'planar_sketch', {
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
            'points': {'a': [1., 2.], 'b': [2., 4.]},
        }, plane.id)
        later = axis_feature('Later rail', (0., 0., 3.), (0., 0., 9.))
        self.graph = FeatureGraph([plane, other_plane, self.axis, suppressed, self.sketch, later])
        self.scene = pv.Plotter(off_screen=True, window_size=(600, 460))
        self.addCleanup(self.scene.close)
        self.manager = ActionManager(self.scene)
        self.manager.parametric_graph = self.graph
        self.manager.start_history_sketch(self.sketch.id)
        self.scene.show(auto_close=False)
        window = QtWidgets.QMainWindow()
        self.addCleanup(window.close)
        language = ShellLanguage(SimpleNamespace(window=window))
        language.locale = 'Russian'
        owner = SimpleNamespace(action_manager=self.manager, plotter=SimpleNamespace(setFocus=lambda: None),
                                shell_language=language)
        self.session = InlineSpatialSketch(owner)
        self.addCleanup(self.session.deleteLater)
        self.addCleanup(self.session.stop)
        self.manager.snap_to_grid = self.manager.snap_to_points = False
        self.session.checkbox.setChecked(True)
        self.assertTrue(self.session.start('line'))
        self.assertEqual(self.session.orientation.count(), 3)

    def choose_axis(self):
        combo = self.session.orientation
        index = combo.findData(self.axis.id)
        self.assertGreaterEqual(index, 0)
        self.assertIn('Ось: Fixture rail', combo.itemText(index))
        combo.setCurrentIndex(index)

    def on_canvas(self, world):
        x, y, _ = self.session.manipulator.project(world)
        vtk = self.scene.iren.interactor
        vtk.SetEventPosition(round(x), round(y))
        # QtInteractor routes a model-view press to this callback; drive
        # the same route at the projected position in our standalone renderer.
        self.manager._on_click()

    def test_canvas_lock_follows_named_axis_and_native_line_reopens_without_moving_old_geometry(self):
        curve = self.session
        self.assertTrue(curve.add_point((2., 3., 4.)))
        pose = tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)
        self.choose_axis()
        self.assertEqual((tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)), pose)
        original_origin, original_axes = curve.basis()
        world_anchor = original_origin + np.array([2., 3., 4.]) @ original_axes
        reference = self.graph.results[self.axis.id]
        x, y, z = curve.manipulator.axes
        np.testing.assert_allclose(x, tuple(reference.direction), atol=1e-12)
        np.testing.assert_allclose(curve.manipulator.anchor, world_anchor)
        self.assertFalse(curve.start_on_reference.isEnabled())
        curve.look_at_plane()
        np.testing.assert_allclose(self.scene.camera.direction, -z, atol=1e-9)
        self.scene.camera.parallel_projection = True
        self.scene.camera.parallel_scale = 14.
        self.scene.camera.clipping_range = (.1, 200.)
        self.scene.render()
        grip = curve.manipulator.vertices[SpatialHandle('axis', 0)][1]
        self.on_canvas(grip)
        self.assertEqual(curve.axis_lock.currentData(), 0)
        self.assertEqual(curve.points, [[2., 3., 4.]])
        self.on_canvas(world_anchor + 8. * x + 3. * y)
        self.assertEqual(len(curve.points), 2)
        actual = original_origin + np.asarray(curve.points[-1]) @ original_axes
        np.testing.assert_allclose(actual, world_anchor + 8. * x, atol=.09)
        self.assertTrue(curve.finish())
        self.manager.finish_history_sketch()
        saved = self.manager.parametric_graph
        sketch = saved.feature_step(self.sketch.id)
        self.assertNotIn(self.axis.id, feature_dependencies(sketch))
        self.assertEqual(sketch.parameters['entities'], self.sketch.parameters['entities'])
        record, = sketch.parameters['inline_spatial_curves']
        self.assertEqual(set(record), {'id', 'kind', 'points'})
        with TemporaryDirectory() as work:
            snapshot = Path(work, 'Named canvas axis.fcad')
            save_snapshot(snapshot, None, [], [], feature_graph=saved)
            reopened = load_snapshot(snapshot, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), saved.to_data())
        curves = dict(projectable_sketch_curves(reopened.results[self.sketch.id]))
        edge, = [candidate for name, candidate in curves.items() if name.startswith('inline3d:')]
        np.testing.assert_allclose(tuple(edge.position_at(1.)), actual, atol=1e-8)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())

    def test_axis_origin_is_opt_in_and_typed_coordinates_stay_in_original_sketch(self):
        curve = self.session
        self.choose_axis()
        self.assertIn('через начало оси', curve.start_on_reference.text())
        origin, sketch_axes = curve.basis()
        np.testing.assert_allclose(curve.manipulator.anchor, origin)
        curve.start_on_reference.setChecked(True)
        reference = self.graph.results[self.axis.id]
        np.testing.assert_allclose(curve.manipulator.anchor, tuple(reference.position))
        curve.look_at_plane()
        np.testing.assert_allclose(self.scene.camera.focal_point, tuple(reference.position))
        for field, value in zip(curve.coordinates, (4., 5., 6.), strict=True):
            field.setValue(value)
        self.assertTrue(curve.add_typed_point())
        self.assertEqual(curve.points, [[4., 5., 6.]])
        np.testing.assert_allclose(curve.manipulator.anchor, origin + np.array([4., 5., 6.]) @ sketch_axes)
        self.assertFalse(curve.start_on_reference.isEnabled())

    def test_changed_and_suppressed_axes_cannot_place_using_a_stale_gizmo(self):
        self.choose_axis()
        curve = self.session
        graph = self.manager.history_edit_graph
        shifted = axis_feature('Fixture rail', (20., -9., 7.), (29., -4., 16.))
        graph.edit(self.axis.id, parameters=shifted.parameters)
        with self.assertRaisesRegex(ValueError, 'axis changed'):
            curve._point_at_cursor()
        curve.refresh()
        self.assertIsNone(curve.manipulator)
        self.assertFalse(curve.click())
        self.assertFalse(curve.points)
        curve.orientation.setCurrentIndex(0)
        self.choose_axis()
        self.assertIsNotNone(curve.manipulator)
        graph.edit(self.axis.id, suppressed=True)
        curve.refresh()
        self.assertEqual(curve.orientation.currentData(), self.axis.id)
        self.assertIn('Ось недоступна', curve.orientation.currentText())
        self.assertFalse(curve.start_on_reference.isEnabled())
        self.assertIsNone(curve.manipulator)
        self.assertFalse(curve.click())
        self.assertFalse(curve.points)
        curve.orientation.setCurrentIndex(0)
        self.assertIsNotNone(curve.manipulator)
        np.testing.assert_allclose(curve.manipulator.axes, curve.basis()[1], atol=1e-10)


if __name__ == '__main__':
    unittest.main()
