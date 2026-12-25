"""A native edge midpoint can pin the next plane without setting orientation."""
from dataclasses import replace
from unittest import TestCase

import build123d as cad
import numpy as np

import test_inline_spatial_work_grid as fixture
from UI.main.spatial_face_orientation import (
    SpatialEdgeMidpointReference, stock_before_sketch, unique_reference_edge,
)


class ScreenMidpointChoiceTest(TestCase):
    def setUp(self):
        self.face = cad.Face.make_rect(40., 24.)
        self.edge = next(e for e in self.face.edges() if abs(e.center().Y + 12.) < 1.e-8)

    def test_perspective_uses_the_projected_native_midpoint_not_pixel_average(self):
        def project(p):
            x, y = p[:2]
            k = 1. + x / 30.
            return x / k, y / k, .5

        native = project(tuple(self.edge.center()))
        start, end = [project(tuple(self.edge.position_at(t))) for t in (0., 1.)]
        average = tuple((a + b) * .5 for a, b in zip(start, end, strict=True))
        self.assertTrue(unique_reference_edge(self.face, native[:2], project, midpoint=True).is_same(self.edge))
        self.assertTrue(unique_reference_edge(self.face, average[:2], project).is_same(self.edge))
        self.assertIsNone(unique_reference_edge(self.face, average[:2], project, midpoint=True))

    def test_clipped_midpoint_and_off_center_hits_do_not_pin_the_plane(self):
        def project(p):
            return (*p[:2], .5 if abs(p[0]) > 1. else 1.05)

        self.assertIsNone(unique_reference_edge(self.face, (0., -12.), project, midpoint=True))
        for ratio in (1., 1.5, 2.):
            def scaled(p):
                return ratio * p[0], ratio * p[1], .5

            self.assertTrue(unique_reference_edge(self.face, (3. * ratio, -10. * ratio),
                                                  scaled, ratio=ratio, midpoint=True).is_same(self.edge))
            self.assertIsNone(unique_reference_edge(self.face, (13. * ratio, -11. * ratio),
                                                    scaled, ratio=ratio, midpoint=True))
        circle = cad.Face(cad.Wire.make_circle(18.))
        self.assertIsNone(unique_reference_edge(circle, (0., 17.8), lambda p: (*p[:2], .5), midpoint=True))


class WorkPlaneMidpointTest(TestCase):
    setUp = fixture.WorkGridTest.setUp
    grid_points = fixture.WorkGridTest.grid_points
    verify_grid_coordinates = fixture.WorkGridTest.verify_grid_coordinates

    def choose_midpoint(self):
        _, _, stock = stock_before_sketch(self.manager)
        top = next(face for face in stock.faces() if face.normal_at().Z > .99999)
        edge = max(top.edges(), key=lambda candidate: (candidate.length, candidate.center().Y))
        midpoint = edge.center()
        inward = (top.center() - midpoint).normalized()
        self.session.pick_offset_midpoint.click()
        self.assertEqual(self.session.reference_picker.mode, 'edge_midpoint')
        self.fixture.point_event(top.center())
        self.session.hover()
        self.assertIsNone(self.session.reference_picker.highlight)
        self.assertFalse(self.session.click())
        self.assertTrue(self.session.reference_picker.active)
        self.fixture.point_event(midpoint + .12 * inward)
        self.session.hover()
        marker = self.session.reference_picker.highlight
        self.assertIsNotNone(marker)
        self.assertFalse(marker.GetPickable())
        self.assertFalse(marker.GetUseBounds())
        np.testing.assert_allclose(marker.mapper.dataset.points, [tuple(midpoint)], atol=1.e-8)
        self.assertTrue(self.session.click())
        self.assertFalse(self.session.reference_picker.active)
        self.assertFalse(self.session.pick_offset_midpoint.isChecked())
        self.assertNotIn('spatial_work_reference_hover', self.scene.actors)
        self.assertNotIn('spatial_work_reference_stock', self.scene.actors)
        ref = self.session.work_plane_witness
        self.assertIsInstance(ref, SpatialEdgeMidpointReference)
        self.assertTrue(ref.edge.is_same(edge))
        np.testing.assert_allclose(ref.resolve(self.session.owner), tuple(midpoint), atol=1.e-9)
        return ref, np.asarray(tuple(midpoint))

    def test_midpoint_repositions_grid_without_replacing_reference_orientation(self):
        self.fixture.select_stock_top()
        self.session.plane.setCurrentText('XZ')
        baseline_orientation = self.session.orientation.currentData()
        camera = tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)
        original, u, v = self.verify_grid_coordinates()
        draft = self.manager.history_edit_graph.to_data()
        ref, midpoint = self.choose_midpoint()
        shifted, x, z = self.verify_grid_coordinates()
        normal = np.cross(u, v)
        self.assertGreater(abs(np.dot(midpoint - original, normal)), 1.e-3)
        self.assertAlmostEqual(float(np.dot(midpoint - shifted, normal)), 0., places=9)
        np.testing.assert_allclose((x, z), (u, v))
        self.assertEqual(self.session.orientation.currentData(), baseline_orientation)
        self.assertEqual(self.session.plane.currentText(), 'XZ')
        self.assertEqual(tuple(self.scene.camera.position), camera[0])
        self.assertEqual(tuple(self.scene.camera.focal_point), camera[1])
        self.assertEqual(self.manager.history_edit_graph.to_data(), draft)
        self.assertEqual(self.session.points, [])
        self.assertEqual(self.session.next_plane_offset.resolve({}), self.session.work_plane_offset)
        self.assertIs(self.session.work_plane_witness, ref)

    def test_witness_keeps_exact_midpoint_through_tilt_then_is_consumed_by_typed_xyz(self):
        ref, midpoint = self.choose_midpoint()
        panel = self.session.work_plane_tilt
        panel.angle.setText('35 deg')
        self.assertTrue(self.session.apply_work_frame_rotation())
        origin, u, v = self.verify_grid_coordinates()
        self.assertAlmostEqual(float(np.dot(midpoint - origin, np.cross(u, v))), 0., places=9)
        self.session.plane.setCurrentText('YZ')
        new_origin, a, b = self.verify_grid_coordinates()
        self.assertAlmostEqual(float(np.dot(midpoint - new_origin, np.cross(a, b))), 0., places=9)
        self.assertIs(self.session.work_plane_witness, ref)
        for field, value in zip(self.session.coordinates, (2., 4., 7.), strict=True):
            field.setValue(value)
        self.assertTrue(self.session.add_typed_point())
        self.assertEqual(self.session.points, [[2., 4., 7.]])
        self.assertIsNone(self.session.work_plane_witness)
        self.assertIsNone(self.session.work_frame_rotation)

    def test_stale_or_mismatched_edge_cannot_silently_replace_a_witness(self):
        ref, _ = self.choose_midpoint()
        invalid = replace(ref, edge_index=-1)
        with self.assertRaisesRegex(ValueError, 'Pick its midpoint again'):
            invalid.resolve(self.session.owner)
        name, = self.manager.history_edit_graph.body_names[ref.source_id]
        self.fixture.owner.model_browser.hidden_body_ids.add(name)
        self.session.refresh()
        self.assertNotIn('sketch_grid', self.scene.actors)
        self.assertTrue(self.session.next_plane_offset.property('invalid'))
        self.assertFalse(self.session.click())
        for field, value in zip(self.session.coordinates, (2., 4., 7.), strict=True):
            field.setValue(value)
        self.assertTrue(self.session.add_typed_point())
        self.assertIsNone(self.session.work_plane_witness)

    def test_cancel_after_preview_preserves_previous_plane_and_no_graph_edit(self):
        self.session.next_plane_offset.setText('2 mm')
        self.assertTrue(self.session.apply_work_plane_offset())
        original = np.asarray(self.verify_grid_coordinates())
        draft = self.manager.history_edit_graph.to_data()
        self.session.pick_offset_midpoint.click()
        self.assertTrue(self.session.reference_picker.active)
        self.assertTrue(self.session.cancel_orientation_pick())
        self.assertFalse(self.session.pick_offset_midpoint.isChecked())
        self.assertNotIn('spatial_work_reference_stock', self.scene.actors)
        np.testing.assert_allclose(self.verify_grid_coordinates(), original)
        self.assertEqual(self.manager.history_edit_graph.to_data(), draft)
