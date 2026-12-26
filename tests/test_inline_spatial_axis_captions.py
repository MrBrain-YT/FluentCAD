"""Rendered local 3D sketch axis text stays subordinate to the actual handles."""
from unittest import TestCase

import numpy as np
import pyvista as pv

from UI.main.spatial_axis_captions import place_axis_captions
from UI.main.spatial_sketch_manipulator import SpatialHandle, SpatialSketchManipulator
from UI.model.ActionManager import ActionManager


class AxisCaptionLayoutTest(TestCase):
    def test_inset_layout_leaves_active_disc_clear_and_is_deterministic(self):
        bounds = (90., 90., 210., 190.)
        handles = [(0, (110., 110.), (198., 116.), (7., 8.), 2),
                   (1, (110., 110.), (194., 122.), (7., 8.), 0),
                   (2, (110., 112.), (112., 165.), (7., 8.), 0)]
        result = place_axis_captions(handles, bounds, 1.)
        self.assertIn(0, result)
        self.assertIn(2, result)
        self.assertEqual(result, place_axis_captions(list(reversed(handles)), bounds, 1.))
        for axis, center in result.items():
            w, h = handles[axis][3]
            x, y = center
            self.assertGreaterEqual(x - w, bounds[0])
            self.assertGreaterEqual(y - h, bounds[1])
            self.assertLess(x + w, bounds[2])
            self.assertLess(y + h, bounds[3])
            for _, _, tip, _, _ in handles:
                closest = np.clip(tip, (x - w, y - h), (x + w, y + h))
                self.assertGreaterEqual(float(np.linalg.norm(closest - tip)), 10.)
        self.assertEqual(place_axis_captions(handles, (190., 109., 205., 135.), 1.5), {})


class AxisCaptionRenderTest(TestCase):
    def test_visible_axis_text_renders_in_inset_without_new_pick_and_removes_props(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        plotter.renderer.SetViewport(.28, .17, .81, .90)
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
        axis_x, axis_z = SpatialHandle('axis', 0), SpatialHandle('axis', 2)
        overlay.configure((0., 0., 0.), np.eye(3), 'XY', 0)
        frame = plotter.screenshot(return_img=True)
        self.assertEqual(set(overlay.axis_captions.states), {0, 1})
        original = dict(overlay.axis_captions.actors)
        label = original[0]
        self.assertEqual(label.GetInput(), 'X')
        self.assertTrue(renderer.HasViewProp(label))
        self.assertFalse(plotter.renderer.HasViewProp(label))
        self.assertFalse(label.GetPickable())
        self.assertFalse(label.GetUseBounds())
        x, y = label.GetPosition()
        y_image = round(frame.shape[0] - 1 - y)
        pixels = frame[y_image - 12:y_image + 13, round(x) - 12:round(x) + 13, :3]
        self.assertGreater(np.count_nonzero((pixels[..., 0] > 170) &
                                           (pixels[..., 1] > 115) &
                                           (pixels[..., 2] < 105)), 8)
        self.assertEqual(overlay.hit(overlay.project(overlay.vertices[axis_x][-1])[:2]), axis_x)
        self.assertIsNone(overlay.hit((x, y)))
        # X-ray text cannot turn the end-on Z direction into an axis target.
        self.assertNotEqual(overlay.hit(overlay.project(overlay.vertices[axis_z][-1])[:2]), axis_z)
        previous_font = label.GetTextProperty().GetFontSize()
        camera.parallel_scale = 30.
        plotter.window_size = (800, 480)
        overlay._before_render()
        self.assertEqual(label.GetTextProperty().GetFontSize(), previous_font)
        self.assertNotEqual(label.GetPosition(), (x, y))
        self.assertIs(overlay.axis_captions.actors[0], label)
        overlay.configure((0., 0., 0.), np.eye(3), 'XY', -1, axes_interactive=False)
        self.assertFalse(label.GetVisibility())
        self.assertFalse(overlay.axis_captions.states)
        overlay.close()
        self.assertFalse(any(renderer.HasViewProp(item) for item in original.values()))

    def test_axis_captions_follow_working_frame_and_hide_on_view_change(self):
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
        axes = np.asarray([[0., 1., 0.], [-1., 0., 0.], [0., 0., 1.]])
        overlay.configure((0., 0., 0.), axes, 'XY', -1)
        self.assertEqual(set(overlay.axis_captions.states), {0, 1})
        x_actor = overlay.axis_captions.actors[0]
        x_tip = overlay.project(overlay.vertices[SpatialHandle('axis', 0)][-1])
        center = overlay.project((0., 0., 0.))
        self.assertAlmostEqual(x_tip[0], center[0])
        self.assertGreater(x_actor.GetPosition()[1], x_tip[1])
        camera.position = (0., 100., 0.)
        camera.up = (0., 0., 1.)
        overlay._before_render()
        self.assertFalse(x_actor.GetVisibility())
        self.assertEqual(set(overlay.axis_captions.states), {1, 2})
        self.assertIs(overlay.axis_captions.actors[0], x_actor)
