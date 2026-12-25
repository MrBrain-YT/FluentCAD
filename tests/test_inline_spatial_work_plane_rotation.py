"""The temporary drawing frame moves the canvas but not authored XYZ."""
from unittest import TestCase

import numpy as np

import test_inline_spatial_work_grid as fixture
from UI.model.spatial_axis_frame import rotate_drawing_frame


class SpatialFrameRotationGeometryTest(TestCase):
    def test_signed_rotation_preserves_hinge_frame_and_reversibility(self):
        for hinge in range(3):
            frame = np.array(((.6, .8, 0.), (-.8, .6, 0.), (0., 0., 1.)))
            other = (hinge + 1) % 3
            expected = np.cross(frame[hinge], frame[other])
            positive = rotate_drawing_frame(frame, hinge, 90.)
            negative = rotate_drawing_frame(frame, hinge, -90.)
            self.assertTrue(np.array_equal(positive[hinge], frame[hinge]))
            np.testing.assert_allclose(positive[other], expected, atol=1.e-12)
            np.testing.assert_allclose(negative[other], -expected, atol=1.e-12)
            np.testing.assert_allclose(negative @ negative.T, np.eye(3), atol=1.e-12)
            np.testing.assert_allclose(rotate_drawing_frame(positive, hinge, -90.), frame, atol=1.e-12)
            self.assertAlmostEqual(np.linalg.det(positive), 1.)

    def test_invalid_frame_hinge_or_angle_fails_closed(self):
        for frame, hinge, angle in ((np.diag([-1., 1., 1.]), 0, 30.), (np.ones((3, 3)), 0, 30.),
                                    (np.eye(3), True, 30.), (np.eye(3), 3, 30.),
                                    (np.eye(3), 0, 360.001), (np.eye(3), 0, float('nan'))):
            with self.subTest(hinge=hinge, angle=angle), self.assertRaises(ValueError):
                rotate_drawing_frame(frame, hinge, angle)


class WorkPlaneRotationTest(TestCase):
    setUp = fixture.WorkGridTest.setUp
    grid_points = fixture.WorkGridTest.grid_points
    verify_grid_coordinates = fixture.WorkGridTest.verify_grid_coordinates
    pick_vertex = fixture.WorkGridTest.pick_vertex

    def stage_rotation(self, axis, text):
        panel = self.session.work_plane_tilt
        panel.axis.setCurrentIndex(panel.axis.findData(axis))
        panel.angle.setText(text)
        return self.session.apply_work_frame_rotation()

    def camera(self):
        return tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point), tuple(self.scene.camera.up)

    def test_rotation_turns_the_actual_grid_and_next_canvas_click_not_camera_or_model(self):
        self.manager.history_edit_graph.set_parameters({'flange': '50 deg'})
        self.fixture.select_stock_top()
        before = self.manager.history_edit_graph.to_data()
        camera = self.camera()
        origin, u, v = self.verify_grid_coordinates()
        normal = np.cross(u, v)
        self.assertTrue(self.stage_rotation(0, 'flange / 2 + 5 град'))
        tilted, axis, elevated = self.verify_grid_coordinates()
        np.testing.assert_allclose(tilted, origin, atol=1.e-9)
        np.testing.assert_allclose(axis, u, atol=1.e-10)
        np.testing.assert_allclose(elevated, np.sqrt(3.) / 2. * v + .5 * normal, atol=1.e-10)
        self.assertEqual(self.camera(), camera)
        self.assertEqual(self.session.points, [])
        self.assertFalse(self.session.work_plane_tilt.angle.property('invalid'))
        self.fixture.point_event(tilted + self.manager.grid_step * (2.12 * axis + 2.76 * elevated))
        local = self.session._point_at_cursor()
        sketch_origin, axes = self.session.basis()
        expected = tilted + self.manager.grid_step * (2. * axis + 3. * elevated)
        np.testing.assert_allclose(sketch_origin + local @ axes, expected, atol=1.e-8)
        self.assertTrue(self.session.add_point(local))
        self.assertIsNone(self.session.work_frame_rotation)
        self.assertEqual(self.session.work_plane_tilt.angle.text(), '0')
        after, u2, v2 = self.verify_grid_coordinates()
        np.testing.assert_allclose((u2, v2), (u, v), atol=1.e-9)
        self.assertAlmostEqual(float(np.dot(expected - after, normal)), 0.)
        self.assertEqual(self.camera(), camera)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)

    def test_pinned_vertex_stays_on_new_plane_and_authored_coordinates_ignore_rotation(self):
        vertex = self.pick_vertex()
        reference = self.session.work_plane_witness
        before = self.manager.history_edit_graph.to_data()
        base, _, _ = self.verify_grid_coordinates()
        camera = self.camera()
        self.assertTrue(self.stage_rotation(1, '-30,5 град'))
        origin, u, v = self.verify_grid_coordinates()
        self.assertGreater(np.linalg.norm(origin - base), .1)
        self.assertAlmostEqual(float(np.dot(vertex - origin, np.cross(u, v))), 0., places=9)
        self.assertIs(self.session.work_plane_witness, reference)
        self.assertEqual(self.camera(), camera)
        self.session.plane.setCurrentText('XZ')
        other, x, z = self.verify_grid_coordinates()
        self.assertAlmostEqual(float(np.dot(vertex - other, np.cross(x, z))), 0., places=9)
        self.assertEqual(self.session.work_frame_rotation, (1, -30.5))
        for field, value in zip(self.session.coordinates, (2., 4., 7.), strict=True):
            field.setValue(value)
        self.assertTrue(self.session.add_typed_point())
        self.assertEqual(self.session.points, [[2., 4., 7.]])
        self.assertIsNone(self.session.work_frame_rotation)
        self.assertIsNone(self.session.work_plane_witness)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)

    def test_formula_error_does_not_replace_the_accepted_plane_and_reset_is_local(self):
        self.fixture.select_stock_top()
        origin, u, v = self.verify_grid_coordinates()
        before = self.manager.history_edit_graph.to_data()
        self.assertTrue(self.stage_rotation(0, '0.5 rad'))
        self.assertAlmostEqual(self.session.work_frame_rotation[1], np.degrees(.5))
        self.assertTrue(self.stage_rotation(0, '22 deg'))
        self.session.next_plane_offset.setText('2 mm')
        self.assertTrue(self.session.apply_work_plane_offset())
        accepted = np.asarray(self.verify_grid_coordinates())
        for text in ('3 mm', 'missing + 1 deg', '999 degrees', '361 deg'):
            with self.subTest(text=text):
                self.assertFalse(self.stage_rotation(1, text))
                self.assertEqual(self.session.work_plane_tilt.angle.text(), text)
                self.assertTrue(self.session.work_plane_tilt.angle.property('invalid'))
                self.assertEqual(self.session.work_frame_rotation, (0, 22.))
                np.testing.assert_allclose(self.verify_grid_coordinates(), accepted)
        self.session.clear_work_frame_rotation()
        np.testing.assert_allclose(self.verify_grid_coordinates(), (origin + 2. * np.cross(u, v), u, v))
        self.assertEqual(self.session.work_plane_offset, 2.)
        self.assertFalse(self.session.work_plane_tilt.angle.property('invalid'))
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)

    def test_hidden_attachment_blocks_rotation_but_not_manual_xyz(self):
        self.pick_vertex()
        self.assertTrue(self.stage_rotation(0, '20 deg'))
        _, body_id, _ = fixture.stock_before_sketch(self.manager)
        name, = self.manager.history_edit_graph.body_names[body_id]
        self.fixture.owner.model_browser.hidden_body_ids.add(name)
        self.session.refresh()
        self.assertFalse(self.stage_rotation(1, '26 deg'))
        self.assertEqual(self.session.work_frame_rotation, (0, 20.))
        self.assertFalse(self.session.click())
        for field, value in zip(self.session.coordinates, (2., 4., 7.), strict=True):
            field.setValue(value)
        self.assertTrue(self.session.add_typed_point())
        self.assertEqual(self.session.points, [[2., 4., 7.]])
        self.assertIsNone(self.session.work_frame_rotation)
