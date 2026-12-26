"""Noninteractive work-plane captions respect the rendered patch boundaries."""
from unittest import TestCase

import numpy as np
import pyvista as pv

from UI.main.spatial_axis_captions import plane_caption_position
from UI.main.spatial_sketch_manipulator import SpatialHandle, SpatialSketchManipulator
from UI.model.ActionManager import ActionManager


class PlaneCaptionLayoutTest(TestCase):
    def test_caption_fits_entire_convex_patch_and_avoids_existing_label(self):
        polygon = np.asarray([[120., 120.], [180., 124.], [170., 154.], [122., 160.]])
        position = plane_caption_position(polygon, (8., 7.))
        self.assertIsNotNone(position)
        self.assertEqual(position, plane_caption_position(polygon[::-1], (8., 7.)))
        self.assertIsNone(plane_caption_position(polygon, (42., 15.)))
        self.assertIsNone(plane_caption_position(polygon, (8., 7.),
                                                 [(np.asarray([110., 110.]), np.asarray([190., 166.]))]))
        partial = plane_caption_position(polygon, (8., 7.), [(np.asarray([139., 130.]), np.asarray([155., 145.]))])
        self.assertNotEqual(partial, position)
        self.assertIsNone(plane_caption_position(np.asarray([[0., 0.], [1., 1.], [2., 2.]]), (8., 7.)))


class PlaneCaptionRenderTest(TestCase):
    def test_caption_has_real_pixels_inside_actual_plane_without_new_pick(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        camera = plotter.camera
        camera.position = (0., 0., 100.)
        camera.focal_point = (0., 0., 0.)
        camera.up = (0., 1., 0.)
        camera.parallel_projection = True
        camera.parallel_scale = 15.
        manager = ActionManager(plotter)
        renderer = manager._viewport_overlay_renderer()
        overlay = SpatialSketchManipulator(plotter, overlay_renderer=renderer)
        self.addCleanup(overlay.close)
        key = SpatialHandle('plane', 'XY')
        overlay.configure((0., 0., 0.), np.eye(3), 'XY', -1)
        shown = plotter.screenshot(return_img=True).copy()
        label = overlay.plane_caption.actor
        self.assertIsNotNone(label)
        self.assertTrue(label.GetVisibility())
        self.assertFalse(label.GetPickable())
        self.assertFalse(label.GetUseBounds())
        self.assertEqual(label.GetInput(), 'XY')
        self.assertTrue(renderer.HasViewProp(label))
        center = label.GetPosition()
        self.assertEqual(overlay.hit(center), key)
        # Compare actual pixels, not actor visibility alone. Temporarily
        # disable the caption sync callback for just the control render.
        overlay.renderer.RemoveObserver(overlay.observer)
        label.VisibilityOff()
        plotter.render()
        hidden = plotter.screenshot(return_img=True).copy()
        mask = np.any(np.abs(shown[..., :3].astype(int) - hidden[..., :3].astype(int)) > 25, axis=2)
        ys, xs = np.nonzero(mask)
        self.assertGreater(len(ys), 10)
        self.assertLessEqual(np.max(np.abs(xs-center[0])), 12)
        self.assertLessEqual(np.max(np.abs(shown.shape[0] - 1 - ys-center[1])), 10)
        self.assertEqual(overlay.hit(center), key)
        overlay.close()
        self.assertFalse(renderer.HasViewProp(label))
        self.assertIsNone(overlay.plane_caption.actor)

    def test_hover_switches_single_caption_and_view_hides_end_on_plane(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        camera = plotter.camera
        camera.position = (0., 0., 100.)
        camera.focal_point = (0., 0., 0.)
        camera.up = (0., 1., 0.)
        camera.parallel_projection = True
        camera.parallel_scale = 15.
        overlay = SpatialSketchManipulator(plotter)
        self.addCleanup(overlay.close)
        overlay.configure((0., 0., 0.), np.eye(3), 'XY', -1)
        label = overlay.plane_caption.actor
        self.assertEqual(label.GetInput(), 'XY')
        self.assertTrue(label.GetVisibility())
        camera.position = (0., 100., 0.)
        camera.up = (0., 0., 1.)
        overlay._before_render()
        self.assertFalse(label.GetVisibility())
        pose = camera.position, camera.focal_point, camera.up
        overlay.set_hover(SpatialHandle('plane', 'XZ'))
        self.assertIs(overlay.plane_caption.actor, label)
        self.assertEqual(label.GetInput(), 'XZ')
        self.assertTrue(label.GetVisibility())
        self.assertEqual(overlay.hit(label.GetPosition()), SpatialHandle('plane', 'XZ'))
        self.assertEqual((camera.position, camera.focal_point, camera.up), pose)
        self.assertEqual(overlay.plane, 'XY')
        overlay.set_hover(None)
        self.assertFalse(label.GetVisibility())
