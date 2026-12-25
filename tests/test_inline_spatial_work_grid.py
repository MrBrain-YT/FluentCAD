"""Rendered and snapped 3D work grids share the same local lattice."""
from unittest import TestCase

import numpy as np

import test_inline_spatial_edge_orientation as edges
import test_inline_spatial_face_orientation as fixtures
from UI.main.spatial_face_orientation import nearest_work_vertex, stock_before_sketch


class WorkGridTest(TestCase):
    def setUp(self):
        fixture = fixtures.InlineSpatialFaceTest()
        fixture.setUpClass()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.fixture = fixture
        self.manager = fixture.manager
        self.session = fixture.session
        self.scene = fixture.scene
        self.manager.set_grid_step(2.3)
        self.manager.snap_to_grid = True

    def grid_points(self):
        actor = self.scene.actors['sketch_grid']
        self.assertFalse(actor.GetPickable())
        return np.asarray(actor.mapper.dataset.points)

    def verify_grid_coordinates(self):
        origin, u, v = self.session.working_grid_frame()
        self.assertFalse(self.scene.actors['sketch_grid'].GetUseBounds())
        normal = np.cross(u, v)
        offsets = self.grid_points() - origin
        np.testing.assert_allclose(offsets @ normal, 0., atol=1.e-8)
        lattice = np.column_stack((offsets @ u, offsets @ v)) / self.manager.grid_step
        np.testing.assert_allclose(lattice, np.round(lattice), atol=1.e-8)
        return origin, u, v

    def test_face_grid_and_snaps_use_face_frame_not_sketch_origin(self):
        plane = self.fixture.select_stock_top()
        origin, u, v = self.verify_grid_coordinates()
        np.testing.assert_allclose(origin, tuple(plane.origin), atol=1.e-9)
        self.fixture.point_event(origin + 2.22 * 2.3 * u + 2.77 * 2.3 * v)
        drawn = self.session._point_at_cursor()
        sketch_origin, axes = self.session.basis()
        np.testing.assert_allclose(sketch_origin + drawn @ axes, origin + 2. * 2.3 * u + 3. * 2.3 * v,
                                   atol=1.e-8)

    def test_axis_lock_keeps_last_point_on_a_shifted_plane_with_same_reference_lattice(self):
        edge_fixture = edges.InlineSpatialEdgeTest()
        edge_fixture.helper = self.fixture
        edge_fixture.manager = self.manager
        edge_fixture.scene = self.scene
        edge_fixture.session = self.session
        edge_axis = edge_fixture.choose_edge()
        for widget, value in zip(self.session.coordinates, (4., 1., 2.), strict=True):
            widget.setValue(value)
        self.assertTrue(self.session.add_typed_point())
        self.session.axis_lock.setCurrentIndex(self.session.axis_lock.findData(0))
        origin, u, v = self.verify_grid_coordinates()
        self.assertGreater(abs(np.dot(origin - np.asarray(tuple(edge_axis.position)), np.cross(u, v))), .1)
        sketch_origin, axes = self.session.basis()
        previous = sketch_origin + np.array([4., 1., 2.]) @ axes
        self.fixture.point_event(origin + 2.25 * 2.3 * u + 2.5 * 2.3 * v)
        point = sketch_origin + self.session._point_at_cursor() @ axes
        self.assertAlmostEqual(float(np.dot(point - origin, u)), 2. * 2.3, places=8)
        self.assertAlmostEqual(float(np.dot(point - previous, v)), 0., places=8)
        self.assertAlmostEqual(float(np.dot(point - previous, np.cross(u, v))), 0., places=8)
        self.assertEqual(self.session.points, [[4., 1., 2.]])

    def test_offset_shifts_face_grid_by_expression_and_is_consumed_by_a_canvas_point(self):
        self.fixture.select_stock_top()
        origin, u, v = self.verify_grid_coordinates()
        normal = np.cross(u, v)
        camera = tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)
        before = self.manager.history_edit_graph.to_data()
        self.session.next_plane_offset.setText('1 in - 20 mm')
        self.assertTrue(self.session.apply_work_plane_offset())
        self.assertAlmostEqual(self.session.work_plane_offset, 5.4)
        shifted, shifted_u, shifted_v = self.verify_grid_coordinates()
        np.testing.assert_allclose(shifted, origin + 5.4 * normal, atol=1.e-9)
        np.testing.assert_allclose((shifted_u, shifted_v), (u, v))
        self.assertEqual((tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)), camera)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.fixture.point_event(shifted + 2.12 * 2.3 * u + 2.76 * 2.3 * v)
        local = self.session._point_at_cursor()
        sketch_origin, axes = self.session.basis()
        world = shifted + 2. * 2.3 * u + 3. * 2.3 * v
        np.testing.assert_allclose(sketch_origin + local @ axes, world, atol=1.e-8)
        self.assertTrue(self.session.add_point(local))
        self.assertEqual(self.session.work_plane_offset, 0.)
        np.testing.assert_allclose(self.verify_grid_coordinates()[0], shifted, atol=1.e-8)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)

    def test_negative_offset_and_locked_axis_keep_reference_lattice_and_typed_xyz(self):
        self.fixture.select_stock_top()
        origin, u, v = self.verify_grid_coordinates()
        self.assertTrue(self.session.add_point([3., 1., 2.]))
        self.session.axis_lock.setCurrentIndex(self.session.axis_lock.findData(0))
        initial, _, _ = self.verify_grid_coordinates()
        self.session.next_plane_offset.setText('-2 mm')
        self.assertTrue(self.session.apply_work_plane_offset())
        shifted, _, _ = self.verify_grid_coordinates()
        normal = np.cross(u, v)
        np.testing.assert_allclose(shifted, initial - 2. * normal, atol=1.e-8)
        sketch_origin, axes = self.session.basis()
        first_world = sketch_origin + np.asarray(self.session.points[0]) @ axes
        self.fixture.point_event(shifted + 2.1 * 2.3 * u + 4.1 * 2.3 * v)
        next_world = sketch_origin + self.session._point_at_cursor() @ axes
        self.assertAlmostEqual(float(np.dot(next_world - origin, u)), 2. * 2.3, places=8)
        self.assertAlmostEqual(float(np.dot(next_world - first_world, v)), 0., places=8)
        self.assertAlmostEqual(float(np.dot(next_world - first_world, normal)), -2., places=8)
        for field, value in zip(self.session.coordinates, (4., 1., 8.), strict=True):
            field.setValue(value)
        self.assertTrue(self.session.add_typed_point())
        self.assertEqual(self.session.points[-1], [4., 1., 8.])
        self.assertEqual(self.session.work_plane_offset, 0.)

    def test_invalid_pending_offset_keeps_the_accepted_plane_and_reset_stays_local(self):
        self.fixture.select_stock_top()
        origin, _, _ = self.verify_grid_coordinates()
        before = self.manager.history_edit_graph.to_data()
        self.session.next_plane_offset.setText('3 mm')
        self.assertTrue(self.session.apply_work_plane_offset())
        shifted = self.verify_grid_coordinates()[0]
        self.session.next_plane_offset.setText('unknown + 1')
        self.assertFalse(self.session.apply_work_plane_offset())
        self.assertEqual(self.session.next_plane_offset.text(), 'unknown + 1')
        self.assertTrue(self.session.next_plane_offset.property('invalid'))
        np.testing.assert_allclose(self.verify_grid_coordinates()[0], shifted)
        self.session.clear_work_plane_offset()
        self.assertFalse(self.session.next_plane_offset.property('invalid'))
        np.testing.assert_allclose(self.verify_grid_coordinates()[0], origin)
        self.assertEqual(self.session.points, [])
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)

    def test_projected_work_vertex_rejects_ties_distinct_in_depth_and_off_screen(self):
        def project(world):
            return world
        a, b = (12., 20., .2), (12., 20., .8)
        self.assertIsNone(nearest_work_vertex([a, b], (13., 20.), project))
        self.assertEqual(nearest_work_vertex([a, a, (13., 20., 2.)], (13., 20.), project), a)
        self.assertIsNone(nearest_work_vertex([a], (23., 20.), project))
        self.assertEqual(nearest_work_vertex([a], (23., 20.), project, ratio=1.5), a)
        self.assertIsNone(nearest_work_vertex([a], (float('nan'), 20.), project))

    def test_scene_vertex_shifts_only_the_plane_and_keeps_face_local_snap(self):
        _, _, shape = stock_before_sketch(self.manager)
        face = next(face for face in shape.faces() if face.normal_at().Z > .99999)
        center = np.asarray(tuple(face.center()))
        vertex = np.asarray(tuple(face.vertices()[0].center()))
        sample = .98 * vertex + .02 * center
        origin, u, v = self.verify_grid_coordinates()
        normal = np.cross(u, v)
        before = self.manager.history_edit_graph.to_data()
        self.assertGreater(abs(np.dot(vertex - origin, normal)), 1.e-3)
        self.session.pick_offset_vertex.click()
        self.assertEqual(self.session.reference_picker.mode, 'vertex')
        self.fixture.point_event(center)
        self.session.hover()
        self.assertIsNone(self.session.reference_picker.highlight)
        self.assertFalse(self.session.click())
        self.fixture.point_event(sample)
        self.session.hover()
        highlight = self.session.reference_picker.highlight
        self.assertIsNotNone(highlight)
        self.assertFalse(highlight.GetPickable())
        self.assertFalse(highlight.GetUseBounds())
        np.testing.assert_allclose(highlight.mapper.dataset.points[0], vertex)
        self.assertTrue(self.session.click())
        self.assertFalse(self.session.pick_offset_vertex.isChecked())
        self.assertFalse(self.session.reference_picker.active)
        self.assertNotIn('spatial_work_reference_hover', self.scene.actors)
        shifted, shifted_u, shifted_v = self.verify_grid_coordinates()
        np.testing.assert_allclose((shifted_u, shifted_v), (u, v))
        self.assertAlmostEqual(float(np.dot(vertex - shifted, normal)), 0., places=9)
        self.assertEqual(self.session.points, [])
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.fixture.point_event(shifted + 2.2 * 2.3 * u + 2.85 * 2.3 * v)
        base, axes = self.session.basis()
        world = base + self.session._point_at_cursor() @ axes
        np.testing.assert_allclose(world, shifted + 2. * 2.3 * u + 3. * 2.3 * v, atol=1.e-8)

    def pick_vertex(self):
        _, _, shape = stock_before_sketch(self.manager)
        face = next(face for face in shape.faces() if face.normal_at().Z > .99999)
        center = np.asarray(tuple(face.center()))
        vertex = np.asarray(tuple(face.vertices()[0].center()))
        self.session.pick_offset_vertex.click()
        self.fixture.point_event(.96 * vertex + .04 * center)
        self.assertTrue(self.session.click())
        return vertex

    def test_reorienting_the_next_plane_keeps_the_chosen_vertex_and_lattice(self):
        vertex = self.pick_vertex()
        reference = self.session.work_plane_witness
        camera = tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)
        before = self.manager.history_edit_graph.to_data()
        self.assertIsNotNone(reference)
        offsets = []
        for plane in ('XY', 'XZ', 'YZ', 'XY'):
            self.session.plane.setCurrentText(plane)
            origin, u, v = self.verify_grid_coordinates()
            normal = np.cross(u, v)
            self.assertAlmostEqual(float(np.dot(vertex - origin, normal)), 0., places=9)
            self.assertAlmostEqual(self.session.next_plane_offset.resolve({}), self.session.work_plane_offset)
            self.assertIs(self.session.work_plane_witness, reference)
            offsets.append(round(self.session.work_plane_offset, 6))
        self.assertEqual(len(set(offsets)), 3)
        self.assertEqual(offsets[0], offsets[-1])
        self.assertEqual((tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)), camera)
        self.assertEqual(self.session.points, [])
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.session.next_plane_offset.setText('2 mm')
        self.assertTrue(self.session.apply_work_plane_offset())
        self.session.plane.setCurrentText('YZ')
        self.assertIsNone(self.session.work_plane_witness)
        self.assertEqual(self.session.work_plane_offset, 2.)

    def test_disappearing_pinned_vertex_blocks_canvas_and_camera_alignment_but_not_typed_xyz(self):
        self.pick_vertex()
        _, identity, _ = stock_before_sketch(self.manager)
        name, = self.manager.history_edit_graph.body_names[identity]
        self.fixture.owner.model_browser.hidden_body_ids.add(name)
        self.session.refresh()
        self.assertNotIn('sketch_grid', self.scene.actors)
        self.assertFalse(self.session.click())
        self.assertTrue(self.session.next_plane_offset.property('invalid'))
        camera = tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)
        self.session.look_at_plane()
        self.assertEqual((tuple(self.scene.camera.position), tuple(self.scene.camera.focal_point)), camera)
        self.assertEqual(self.session.points, [])
        for field, value in zip(self.session.coordinates, (2., 4., 7.), strict=True):
            field.setValue(value)
        self.assertTrue(self.session.add_typed_point())
        self.assertEqual(self.session.points, [[2., 4., 7.]])
        self.assertIsNone(self.session.work_plane_witness)
        self.assertFalse(self.session.next_plane_offset.property('invalid'))

    def test_stale_vertex_picker_clears_its_preview_without_moving_the_plane(self):
        self.session.pick_offset_vertex.click()
        self.assertTrue(self.session.reference_picker.active)
        self.manager.history_edit_graph.edit(self.fixture.body.id, suppressed=True)
        self.assertFalse(self.session.click())
        self.assertFalse(self.session.pick_offset_vertex.isChecked())
        self.assertFalse(self.session.reference_picker.active)
        self.assertEqual(self.session.work_plane_offset, 0.)
        self.assertEqual(self.session.points, [])

    def test_plane_switch_and_visibility_restore_original_2d_grid_on_exit(self):
        settings = self.manager.grid_step
        self.fixture.select_stock_top()
        self.session.plane.setCurrentText('YZ')
        self.verify_grid_coordinates()
        self.manager.set_grid_visible(False)
        self.assertNotIn('sketch_grid', self.scene.actors)
        self.assertTrue(self.manager.snap_to_grid)
        self.manager.set_grid_visible(True)
        self.verify_grid_coordinates()
        self.session.stop()
        origin, axes = self.session.basis()
        offsets = self.grid_points() - origin
        np.testing.assert_allclose(offsets @ axes[2], 0., atol=1.e-8)
        lattice = offsets @ axes[:2].T / settings
        np.testing.assert_allclose(lattice, np.round(lattice), atol=1.e-8)
        self.assertEqual(self.manager.grid_step, settings)

    def test_stale_reference_clears_3d_grid_instead_of_showing_original_grid(self):
        self.fixture.select_stock_top()
        self.manager.history_edit_graph.edit(self.fixture.body.id, suppressed=True)
        self.session.refresh()
        self.assertNotIn('sketch_grid', self.scene.actors)
        self.assertFalse(self.session.click())
        self.session.next_plane_offset.setText('2 mm')
        self.assertFalse(self.session.apply_work_plane_offset())
        self.assertEqual(self.session.work_plane_offset, 0.)
        self.session.stop()
        self.assertIn('sketch_grid', self.scene.actors)

    def test_camera_zoom_changes_visible_range_not_world_station_phase(self):
        self.fixture.select_stock_top()
        initial, u, v = self.verify_grid_coordinates()
        self.scene.camera.parallel_scale = 35.
        self.scene.camera.focal_point = tuple(initial + 9.1 * u - 4.7 * v)
        self.manager.update_grid_lod()
        new, _, _ = self.verify_grid_coordinates()
        np.testing.assert_allclose(new, initial, atol=1.e-10)
