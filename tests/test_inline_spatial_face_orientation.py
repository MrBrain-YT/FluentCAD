"""Actual viewport face selection remains a transient 3D sketch orientation."""
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.inline_spatial_sketch import InlineSpatialSketch
from UI.main.spatial_face_orientation import exact_face_plane, stock_before_sketch
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


class InlineSpatialFaceTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.body = Feature.create('Prior fixture', 'primitive', {
            'type': 'box', 'dimensions': [16., 12., 6.], 'position': [5., 2., 4.],
        })
        support = Feature.create('Sketch datum', 'datum_plane', {
            'origin': [-8., -3., 1.], 'normal': [0., .6, .8], 'x_dir': [1., 0., 0.],
        })
        self.sketch = Feature.create('Spatial trace', 'planar_sketch', {'entities': []}, support.id)
        self.later = Feature.create('Later solid', 'primitive', {
            'type': 'box', 'dimensions': [20., 14., 3.], 'position': [5., 2., 18.],
        })
        self.graph = FeatureGraph([self.body, support, self.sketch, self.later])
        self.scene = pv.Plotter(off_screen=True, window_size=(760, 570))
        self.addCleanup(self.scene.close)
        self.manager = ActionManager(self.scene)
        self.manager.parametric_graph = self.graph
        self.manager.start_history_sketch(self.sketch.id)
        self.manager.snap_to_grid = self.manager.snap_to_points = False
        self.scene.camera_position = [(5., 2., 38.), (5., 2., 5.), (0., 1., 0.)]
        self.scene.camera.parallel_projection = True
        self.scene.camera.parallel_scale = 16.
        self.scene.camera.clipping_range = (.1, 150.)
        self.scene.show(auto_close=False)
        self.browser = SimpleNamespace(hidden_body_ids=set(), hidden_bodies=set())
        self.owner = SimpleNamespace(action_manager=self.manager, model_browser=self.browser,
                                     plotter=SimpleNamespace(setFocus=lambda: None))
        self.session = InlineSpatialSketch(self.owner)
        self.addCleanup(self.session.deleteLater)
        self.addCleanup(self.session.stop)
        self.session.checkbox.setChecked(True)
        self.assertTrue(self.session.start('line'))

    def point_event(self, world):
        renderer = self.scene.renderer
        renderer.SetWorldPoint(*tuple(world), 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        self.scene.iren.interactor.SetEventPosition(round(x), round(y))

    def select_stock_top(self):
        self.assertTrue(self.session.pick_face.isEnabled())
        _, identity, shape = stock_before_sketch(self.manager)
        self.assertEqual(identity, self.body.id)
        face = next(face for face in shape.faces() if face.normal_at().Z > .99999)
        before = tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)
        self.session.pick_face.click()
        picker = self.session.reference_picker
        self.assertTrue(picker.active)
        self.assertTrue(picker.actor.GetPickable())
        self.point_event(face.center())
        self.session.hover()
        self.assertIsNotNone(picker.highlight)
        self.assertFalse(picker.highlight.GetPickable())
        self.assertTrue(self.session.click())
        self.assertFalse(picker.active)
        self.assertNotIn('spatial_work_reference_stock', self.scene.actors)
        self.assertNotIn('spatial_work_reference_hover', self.scene.actors)
        self.assertEqual(self.session.points, [])
        self.assertEqual((tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)), before)
        return exact_face_plane(face)

    def test_select_top_face_then_place_and_reopen_in_original_sketch_coordinates(self):
        self.session.plane.setCurrentText('XZ')
        face_plane = self.select_stock_top()
        self.assertEqual(self.session.plane.currentText(), 'XY')
        self.assertTrue(self.session.start_on_reference.isChecked())
        normal = np.asarray(tuple(face_plane.z_dir))
        np.testing.assert_allclose(self.session.manipulator.anchor, tuple(face_plane.origin), atol=1.e-9)
        np.testing.assert_allclose(self.session.manipulator.axes[2], normal, atol=1.e-9)
        first = face_plane.origin + face_plane.x_dir * 6. + face_plane.y_dir * 4.5
        self.point_event(first)
        self.assertTrue(self.session.click())
        origin, axes = self.session.basis()
        xyz = self.session.points[0]
        np.testing.assert_allclose(origin + np.asarray(xyz) @ axes, tuple(first), atol=.065)
        np.testing.assert_allclose(self.session.manipulator.anchor, origin + np.asarray(xyz) @ axes, atol=1.e-9)
        for widget, value in zip(self.session.coordinates, (11., 2., 3.), strict=True):
            widget.setValue(value)
        self.assertTrue(self.session.add_typed_point())
        self.assertIsNotNone(self.session.manipulator)
        second = origin + np.asarray([11., 2., 3.]) @ axes
        third = second + np.asarray(tuple(face_plane.x_dir)) * 7. + np.asarray(tuple(face_plane.y_dir)) * 4.
        self.point_event(third)
        self.assertTrue(self.session.click())
        final = self.session.points[-1]
        np.testing.assert_allclose(origin + np.asarray(final) @ axes, third, atol=.065)
        self.assertTrue(self.session.finish())
        self.manager.finish_history_sketch()
        reopened = FeatureGraph.from_data(self.manager.parametric_graph.to_data())
        record, = reopened.feature_step(self.sketch.id).parameters['inline_spatial_curves']
        self.assertEqual(record['points'], [xyz, [11., 2., 3.], final])
        self.assertEqual(set(record), {'id', 'kind', 'points'})
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(), self.graph.to_data())

    def test_changed_stock_and_hidden_reference_block_viewport_but_not_typed_xyz(self):
        self.select_stock_top()
        graph = self.manager.history_edit_graph
        name, = graph.body_names[self.body.id]
        self.browser.hidden_body_ids.add(name)
        self.session.refresh()
        self.assertIsNone(self.session.manipulator)
        self.assertFalse(self.session.click())
        self.browser.hidden_body_ids.clear()
        graph.edit(self.body.id, parameters={**self.body.parameters, 'position': [5., 2., 9.]})
        self.assertFalse(self.session.click())
        self.assertEqual(self.session.points, [])
        for widget, value in zip(self.session.coordinates, (3., 2., 1.), strict=True):
            widget.setValue(value)
        self.assertTrue(self.session.add_typed_point())
        self.assertEqual(self.session.points, [[3., 2., 1.]])

    def test_escape_equivalent_cancel_keeps_curve_and_camera_state(self):
        origin = tuple(self.scene.camera.position)
        self.session.add_point([3., 1., 2.])
        self.session.pick_face.click()
        self.assertTrue(self.session.cancel_orientation_pick())
        self.assertFalse(self.session.reference_picker.active)
        self.assertFalse(self.session.pick_face.isChecked())
        self.assertEqual(self.session.points, [[3., 1., 2.]])
        self.assertEqual(tuple(self.scene.camera.position), origin)
        self.assertTrue(self.session.active)
        self.assertFalse(self.session.cancel_orientation_pick())

    def test_hidden_stock_does_not_create_a_pickable_reference_actor(self):
        _, identity, _ = stock_before_sketch(self.manager)
        name, = self.manager.history_edit_graph.body_names[identity]
        self.browser.hidden_body_ids.add(name)
        self.session.pick_face.click()
        self.assertFalse(self.session.reference_picker.active)
        self.assertFalse(self.session.pick_face.isChecked())
        self.assertNotIn('spatial_work_reference_stock', self.scene.actors)
        self.assertEqual(self.session.points, [])

    def test_curved_side_does_not_replace_orientation_or_place_a_point(self):
        graph = self.manager.history_edit_graph
        cylinder = replace(self.body, parameters={
            'type': 'cylinder', 'dimensions': [5., 9.], 'position': [5., 2., 4.],
        })
        self.manager.history_edit_graph = graph.replacing(cylinder)
        self.scene.camera_position = [(40., 2., 6.), (5., 2., 6.), (0., 0., 1.)]
        self.session.refresh()
        self.session.pick_face.click()
        self.assertTrue(self.session.reference_picker.active)
        self.point_event((10., 2., 6.))
        face_index, _ = self.manager._get_face_under_mouse(self.session.reference_picker.actor)
        self.assertGreaterEqual(face_index, 0)
        self.assertFalse(self.session.click())
        self.assertEqual(self.session.points, [])
        self.assertIsNone(self.session.orientation.currentData())
        self.assertTrue(self.session.cancel_orientation_pick())
