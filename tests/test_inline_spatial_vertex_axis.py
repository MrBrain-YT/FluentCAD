"""A two-stage temporary drawing axis from independently pinned model vertices."""
from unittest import TestCase

import build123d as cad
import numpy as np

import test_inline_spatial_work_grid as fixture
from test_round_face_modifications import _frozen
from UI.main.spatial_face_orientation import SpatialTwoVertexAxis, vertex_pair_axis
from UI.model.feature_graph import FeatureGraph


class VertexPairGeometryTest(TestCase):
    def test_selected_order_and_degenerate_pairs(self):
        first, second = (-5., 8., 2.), (3., 1., 6.)
        direction = np.subtract(second, first)
        direction /= np.linalg.norm(direction)
        axis = vertex_pair_axis(first, second)
        backwards = vertex_pair_axis(second, first)
        np.testing.assert_allclose(tuple(axis.position), first)
        np.testing.assert_allclose(tuple(axis.direction), direction)
        np.testing.assert_allclose(tuple(backwards.position), second)
        np.testing.assert_allclose(tuple(backwards.direction), -direction)
        for end in (first, (-5., 8., 2.+1.e-9), (0., float('nan'), 1.), (1., 2.)):
            with self.subTest(end=end):
                with self.assertRaisesRegex(ValueError, 'different second vertex'):
                    vertex_pair_axis(first, end)


class VertexPairViewportTest(TestCase):
    grid_points = fixture.WorkGridTest.grid_points
    verify_grid_coordinates = fixture.WorkGridTest.verify_grid_coordinates

    def setUp(self):
        fixture.WorkGridTest.setUp(self)
        parts = [cad.Box(8., 9., height).translate((x, y, height/2.))
                 for x, y, height in ((-9., -2., 4.), (8., 3., 7.))]
        self.stock = _frozen(cad.Compound(parts))
        old = self.manager.history_edit_graph
        sketch = old.feature_step(self.manager.history_edit_id)
        datum = old.feature_step(sketch.input_id)
        self.graph = FeatureGraph([self.stock, datum, sketch])
        self.manager.history_edit_graph = self.manager.parametric_graph = self.graph
        self.session.refresh()
        self.scene.camera_position = [(0., 0., 75.), (0., 0., 5.), (0., 1., 0.)]
        self.scene.camera.parallel_scale = 21.
        self.camera = tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)
        self.original = self.graph.to_data()
        self.vertices = []
        self.probes = []
        self.hidden = {}
        names = self.graph.body_names[self.stock.id]
        for body, name in zip(self.graph.results[self.stock.id].solids(), names, strict=True):
            face = next(f for f in body.faces() if f.normal_at().Z > .99999)
            point = min(tuple(v.center()) for v in face.vertices())
            inward = (face.center()-cad.Vector(point)).normalized()
            self.vertices.append(point)
            self.probes.append(tuple(cad.Vector(point)+.20*inward))
            self.hidden[point] = name

    def pick_first(self):
        self.session.pick_vertex_axis.click()
        picker = self.session.reference_picker
        self.assertEqual(picker.mode, 'two_vertices')
        self.fixture.point_event(self.probes[0])
        self.session.hover()
        self.assertTrue(self.session.click())
        self.assertTrue(picker.active)
        self.assertTrue(self.session.pick_vertex_axis.isChecked())
        np.testing.assert_allclose(picker.first_vertex.point, self.vertices[0])
        np.testing.assert_allclose(picker.first_marker.mapper.dataset.points[0], self.vertices[0])
        self.assertFalse(picker.first_marker.GetPickable())
        self.assertFalse(picker.first_marker.GetUseBounds())
        self.assertEqual(self.session.points, [])
        self.assertEqual(self.graph.to_data(), self.original)
        return picker

    def test_cross_body_axis_preview_is_directed_and_hiding_second_body_invalidates_it(self):
        picker = self.pick_first()
        self.session.hover()
        self.assertIsNone(picker.highlight)
        self.assertFalse(self.session.click())
        self.assertTrue(picker.active)
        self.fixture.point_event(self.probes[1])
        self.session.hover()
        self.assertIsNotNone(picker.highlight)
        self.assertFalse(picker.highlight.GetPickable())
        self.assertFalse(picker.highlight.GetUseBounds())
        np.testing.assert_allclose(picker.highlight.mapper.dataset.points, self.vertices)
        self.assertTrue(self.session.click())
        self.assertFalse(picker.active)
        self.assertIsNone(picker.first_marker)
        self.assertFalse(self.session.pick_vertex_axis.isChecked())
        self.assertNotIn('spatial_work_reference_first_vertex', self.scene.actors)
        reference = self.session._model_reference
        self.assertIsInstance(reference, SpatialTwoVertexAxis)
        self.assertEqual(self.session.orientation.currentData(), reference.key)
        solved = self.session._orientation_reference()
        origin, u, v = self.verify_grid_coordinates()
        desired = np.subtract(self.vertices[1], self.vertices[0])
        desired /= np.linalg.norm(desired)
        np.testing.assert_allclose(tuple(solved.position), self.vertices[0], atol=1.e-9)
        np.testing.assert_allclose(u, desired, atol=1.e-9)
        self.assertAlmostEqual(float(np.dot(origin-self.vertices[0], np.cross(u, v))), 0., places=9)
        self.assertEqual(self.session.points, [])
        self.assertEqual(self.graph.to_data(), self.original)
        self.assertEqual((tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)), self.camera)
        self.fixture.owner.model_browser.hidden_body_ids.add(self.hidden[self.vertices[1]])
        self.session.refresh()
        with self.assertRaisesRegex(ValueError, 'Pick both vertices again'):
            self.session._orientation_reference()
        self.assertFalse(self.session.click())
        self.assertNotIn('sketch_grid', self.scene.actors)
        for field, value in zip(self.session.coordinates, (2., 5., 8.), strict=True):
            field.setValue(value)
        self.assertTrue(self.session.add_typed_point())
        self.assertEqual(self.session.points, [[2., 5., 8.]])

    def test_cancel_after_first_vertex_keeps_the_existing_plane_and_draft(self):
        self.assertTrue(self.session.add_point([3., 1., 2.]))
        original = self.session.orientation.currentData()
        frame = np.array(self.verify_grid_coordinates())
        self.session.pick_vertex_axis.click()
        self.fixture.point_event(self.probes[0])
        self.assertTrue(self.session.click())
        self.assertIsNotNone(self.session.reference_picker.first_marker)
        self.assertTrue(self.session.cancel_orientation_pick())
        self.assertIsNone(self.session.reference_picker.first_marker)
        self.assertFalse(self.session.pick_vertex_axis.isChecked())
        self.assertNotIn('spatial_work_reference_stock', self.scene.actors)
        self.assertEqual(self.session.orientation.currentData(), original)
        np.testing.assert_allclose(self.verify_grid_coordinates(), frame)
        self.assertEqual(self.session.points, [[3., 1., 2.]])
        self.assertEqual(self.graph.to_data(), self.original)
