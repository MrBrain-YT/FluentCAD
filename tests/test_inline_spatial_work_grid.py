"""Rendered and snapped 3D work grids share the same local lattice."""
from unittest import TestCase

import numpy as np

import test_inline_spatial_edge_orientation as edges
import test_inline_spatial_face_orientation as fixtures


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
