"""The 3D sketch cursor selects only visible, intentionally sized handles."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np
from PySide6 import QtWidgets

from UI.main.inline_spatial_sketch import InlineSpatialSketch
from UI.main.spatial_sketch_manipulator import (PLANE_AXES, SpatialHandle, SpatialSketchManipulator,
                                                 drawing_plane_for_axis, manipulator_vertices, pick_spatial_handle)


AXIS_X = SpatialHandle('axis', 0)
AXIS_Z = SpatialHandle('axis', 2)
PLANE_XY = SpatialHandle('plane', 'XY')
PLANE_XZ = SpatialHandle('plane', 'XZ')
PLANE_YZ = SpatialHandle('plane', 'YZ')


def xy(world):
    x, y, z = world
    return (x + 400., y + 230., .5 + z / 2000.)


def iso(world):
    x, y, z = world
    return (400. + x - y * .44, 230. + z + y * .53, .5 + y / 1400.)


def screen_center(vertices, key, project):
    return np.asarray([project(p) for p in vertices[key]]).mean(axis=0)[:2]


class SpatialHandleGeometryTest(TestCase):
    def setUp(self):
        self.vertices = manipulator_vertices((0., 0., 0.), np.eye(3), 70.)

    def test_xy_view_selects_exposed_patch_and_axis_without_capturing_ordinary_cursor(self):
        check = lambda pointer, **opts: pick_spatial_handle(self.vertices, pointer, xy, **opts)
        np.testing.assert_array_equal(self.vertices[AXIS_X], [(0., 0., 0.), (70., 0., 0.)])
        self.assertEqual(check(screen_center(self.vertices, PLANE_XY, xy)), PLANE_XY)
        self.assertEqual(check((470., 231.)), AXIS_X)
        self.assertIsNone(check((470., 231.), allow_axes=False))
        self.assertIsNone(check((400., 230.)))  # coincident with the end-on Z handle
        self.assertIsNone(check((438., 231.)))  # shaft is not a button
        self.assertIsNone(check((395., 227.)))
        self.assertIsNone(drawing_plane_for_axis(2, 'XY', self.vertices, xy))

    def test_isometric_axis_chooses_visible_workplane_without_requiring_reorientation(self):
        endpoint = iso(self.vertices[AXIS_Z][-1])[:2]
        self.assertEqual(pick_spatial_handle(self.vertices, endpoint, iso), AXIS_Z)
        self.assertEqual(drawing_plane_for_axis(2, 'XY', self.vertices, iso), 'XZ')
        self.assertEqual(drawing_plane_for_axis(2, 'YZ', self.vertices, iso), 'YZ')
        for key in (PLANE_XY, PLANE_XZ, PLANE_YZ):
            self.assertEqual(pick_spatial_handle(self.vertices, screen_center(self.vertices, key, iso), iso), key)

    def test_device_pixel_radius_and_clipping_do_not_create_new_axes(self):
        dense = lambda world: (2. * xy(world)[0], 2. * xy(world)[1], xy(world)[2])
        self.assertEqual(pick_spatial_handle(self.vertices, (954., 461.), dense, ratio=2.), AXIS_X)
        self.assertIsNone(pick_spatial_handle(self.vertices, (960., 461.), dense, ratio=2.))
        def clipped(world):
            x, y, depth = xy(world)
            return (x, y, 1.01 if world[0] > 45 else depth)
        self.assertIsNone(pick_spatial_handle(self.vertices, (470., 230.), clipped))
        self.assertIsNone(pick_spatial_handle(self.vertices, (np.nan, 0), xy))
        with self.assertRaisesRegex(ValueError, 'frame is unavailable'):
            manipulator_vertices([0., 0., 0.], np.eye(3), float('inf'))

    def test_overlapping_planes_choose_depth_at_pointer_not_average_depth(self):
        patches = {
            PLANE_XY: np.asarray([[0., 0., .1], [60., 0., .7], [60., 60., .7], [0., 60., .1]]),
            PLANE_XZ: np.asarray([[0., 0., .45], [60., 0., .45], [60., 60., .45], [0., 60., .45]]),
        }
        self.assertEqual(pick_spatial_handle(patches, (5., 30.), tuple), PLANE_XY)
        self.assertEqual(pick_spatial_handle(patches, (55., 30.), tuple), PLANE_XZ)

    def test_scaled_rotated_frame_translates_every_plane_and_axis(self):
        origin = np.asarray([7., -12., 3.])
        axes = np.asarray([[0., 1., 0.], [-1., 0., 0.], [0., 0., 1.]])
        data = manipulator_vertices(origin, axes, 20.)
        np.testing.assert_allclose(data[AXIS_X][1], [7., 8., 3.])
        for name, (i, j, normal) in PLANE_AXES.items():
            local = (data[SpatialHandle('plane', name)] - origin) @ axes.T
            np.testing.assert_allclose(local[:, normal], 0.)
            self.assertEqual(set(local[:, i].round(8)), {5., 10.6})
            self.assertEqual(set(local[:, j].round(8)), {5., 10.6})


class SpatialManipulatorSessionTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        camera = SimpleNamespace(parallel_scale=140.)
        self.manager = Mock(plotter=Mock(camera=camera), sketch_editing=True, snap_to_grid=False, snap_to_points=False)
        self.manager.active_center = np.asarray((10., 20., 30.))
        self.manager.u_axis = np.asarray((0., 1., 0.))
        self.manager.v_axis = np.asarray((-1., 0., 0.))
        self.manager.active_normal = np.asarray((0., 0., 1.))
        self.manager.history_edit_graph = None
        self.owner = SimpleNamespace(action_manager=self.manager, plotter=self.manager.plotter)
        self.session = InlineSpatialSketch(self.owner)
        self.addCleanup(self.session.deleteLater)
        self.session.kind = 'line'
        self.session.points = [[2., 4., 6.]]
        self.session.manipulator = Mock()
        self.session._update_preview = Mock()
        self.session._sync_axis_lock()
        self.session.add_point = Mock(return_value=True)

    def test_plane_selection_changes_only_future_point_and_keeps_view_unchanged(self):
        handle = PLANE_XZ
        self.session.manipulator.hit.return_value = handle
        with patch.object(self.session, '_orient') as orient:
            self.assertTrue(self.session.click())
            orient.assert_not_called()
        self.assertEqual(self.session.plane.currentText(), 'XZ')
        self.assertEqual(self.session.points, [[2., 4., 6.]])
        self.session.add_point.assert_not_called()
        center, axes, plane, lock = self.session.manipulator.configure.call_args.args
        np.testing.assert_allclose(center, [6., 22., 36.])
        np.testing.assert_allclose(axes[1], [-1., 0., 0.])
        self.assertEqual((plane, lock), ('XZ', -1))
        self.session.manipulator.hit.return_value = None
        self.manager._screen_to_drawing_plane.return_value = np.asarray([6., 28., 39.])
        self.assertTrue(self.session.click())
        np.testing.assert_allclose(self.session.add_point.call_args.args[0], [8., 4., 9.])

    def test_start_and_palette_plane_change_keep_camera_while_look_is_explicit(self):
        manager=self.manager
        manager.history_edit_id='sketch'
        manager.get_current_sketch_data.return_value={'sketch_func':[]}
        self.session.checkbox.setChecked(True)
        self.session.kind = None
        self.session.points = []
        with patch.object(self.session,'_orient') as orient:
            self.assertTrue(self.session.start('fit_spline'))
            orient.assert_not_called()
            self.assertIs(manager.inline_spatial_session,self.session)
            self.assertEqual(self.session.manipulator.configure.call_args.args[2],'XY')
            self.session.points=[[2.,4.,6.]]
            self.session._sync_axis_lock()
            self.session.axis_lock.setCurrentIndex(self.session.axis_lock.findData(1))
            self.session.plane.setCurrentText('XZ')
            orient.assert_not_called()
            self.assertEqual(self.session.axis_lock.currentData(),-1)
            self.assertEqual(self.session.manipulator.configure.call_args.args[2],'XZ')
            self.assertEqual(self.session.points,[[2.,4.,6.]])
            self.session._update_preview.assert_called_with(None)
            self.session.look_plane.click()
            normal,up=orient.call_args.args
            np.testing.assert_array_equal(normal,[1.,0.,0.])
            np.testing.assert_array_equal(up,[0.,0.,1.])
            self.session.look_3d.click()
            normal,_=orient.call_args.args
            self.assertAlmostEqual(np.linalg.norm(normal),1.)
            self.assertEqual(orient.call_count,2)
            self.assertEqual(self.session.points,[[2.,4.,6.]])

    def test_edge_on_scene_pick_preserves_points_and_precise_input_can_continue(self):
        self.session.manipulator.hit.return_value=None
        self.manager._screen_to_drawing_plane.side_effect=ValueError('View is parallel to the sketch plane.')
        points=self.session.points.copy()
        self.assertFalse(self.session.click())
        self.session.add_point.assert_not_called()
        self.session._update_preview.assert_called_with(None)
        self.assertEqual(self.session.points,points)
        self.assertIn('Look at Plane',self.manager.status_callback.call_args.args[0])
        for field,value in zip(self.session.coordinates,(3.,4.,5.),strict=True):
            field.setValue(value)
        self.session.add_typed_point()
        self.session.add_point.assert_called_once_with((3.,4.,5.))

    def test_axis_controls_canvas_placement_but_never_override_typed_coordinates(self):
        self.session.manipulator.hit.return_value = AXIS_Z
        self.session.manipulator.axis_plane.return_value = 'YZ'
        self.assertTrue(self.session.click())
        self.assertEqual((self.session.plane.currentText(), self.session.axis_lock.currentData()), ('YZ', 2))
        self.session.manipulator.hit.return_value = None
        self.manager._screen_to_drawing_plane.return_value = np.asarray([2., 22., 43.])
        self.assertTrue(self.session.click())
        np.testing.assert_allclose(self.session.add_point.call_args.args[0], [2., 4., 13.])
        for field, value in zip(self.session.coordinates, (11., 13., 15.), strict=True):
            field.setValue(value)
        self.session.add_typed_point()
        self.assertEqual(self.session.add_point.call_args.args[0], (11., 13., 15.))
        self.session.manipulator.hit.return_value = AXIS_Z
        self.assertTrue(self.session.click())
        self.assertEqual(self.session.axis_lock.currentData(), -1)

    def test_curve_types_can_lock_the_next_point_only_after_the_first_point(self):
        for kind in ('arc', 'fit_spline'):
            with self.subTest(kind=kind):
                self.session.kind = kind
                self.session.points = []
                self.session._sync_axis_lock()
                self.assertFalse(self.session.axis_lock.isEnabled())
                self.session.points = [[2., 4., 6.]]
                self.session._sync_axis_lock()
                self.assertTrue(self.session.axis_lock.isEnabled())
                self.session.manipulator.hit.return_value = AXIS_Z
                self.session.manipulator.axis_plane.return_value = 'XZ'
                self.assertTrue(self.session.click())
                self.assertTrue(self.session.manipulator.hit.call_args.kwargs['allow_axes'])
                self.session.add_point.assert_not_called()
                self.session._choose_handle(PLANE_XY)

    def test_hiding_a_handle_cancels_the_hover_preview_and_stop_unhooks_the_overlay(self):
        self.session.manipulator.hit.return_value = PLANE_XY
        overlay = self.session.manipulator
        with patch.object(self.session, '_point_at_cursor') as cursor:
            self.session.hover()
            cursor.assert_not_called()
        self.session._update_preview.assert_called_with(None)
        overlay.set_hover.assert_called_with(PLANE_XY)
        self.assertTrue(self.session.stop())
        overlay.close.assert_called_once()
        self.assertIsNone(self.session.manipulator)
        self.assertIsNone(self.manager.inline_spatial_session)


class SpatialManipulatorRendererTest(TestCase):
    def test_actor_geometry_and_picking_keep_the_same_sizes_on_viewport_resize(self):
        import pyvista as pv
        from UI.model.ActionManager import ActionManager

        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        plotter.camera.position = (0., 0., 100.)
        plotter.camera.focal_point = (0., 0., 0.)
        plotter.camera.up = (0., 1., 0.)
        plotter.camera.parallel_projection = True
        plotter.camera.parallel_scale = 15.
        overlay_renderer = ActionManager(plotter)._viewport_overlay_renderer()
        overlay = SpatialSketchManipulator(plotter, overlay_renderer=overlay_renderer)
        self.addCleanup(overlay.close)
        overlay.configure((0., 0., 0.), np.eye(3), 'XY', -1)
        actor = overlay.actors[AXIS_X][1]
        self.assertFalse(actor.GetPickable())
        self.assertEqual(overlay_renderer.GetLayer(), 1)
        self.assertFalse(overlay_renderer.GetPreserveDepthBuffer())
        self.assertTrue(overlay_renderer.HasViewProp(actor))
        self.assertFalse(plotter.renderer.HasViewProp(actor))
        self.assertFalse(actor.GetUseBounds())
        u0, v0, _ = overlay.project(overlay.vertices[AXIS_X][-1])
        self.assertEqual(overlay.hit((u0, v0)), AXIS_X)
        plotter.camera.parallel_scale = 30.
        overlay._before_render()
        u1, v1, _ = overlay.project(overlay.vertices[AXIS_X][-1])
        self.assertAlmostEqual(u1, u0, places=6)
        self.assertAlmostEqual(v1, v0, places=6)
        self.assertIs(overlay.actors[AXIS_X][1], actor)
        self.assertEqual(overlay.hit((u1, v1)), AXIS_X)
        self.assertEqual(overlay.actors[AXIS_X][0].n_verts, 1)
        overlay.configure((0., 0., 0.), np.eye(3), 'XY', -1, axes_interactive=False)
        self.assertEqual(overlay.actors[AXIS_X][0].n_verts, 0)
        plotter.window_size = (800, 620)
        overlay._before_render()
        center = overlay.project((0., 0., 0.))
        endpoint = overlay.project(overlay.vertices[AXIS_X][-1])
        self.assertAlmostEqual(endpoint[0] - center[0], 67., places=6)
        self.assertAlmostEqual(endpoint[1] - center[1], 0., places=6)
