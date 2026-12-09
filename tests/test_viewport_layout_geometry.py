"""Logical screen routing must agree with the framebuffer at fractional DPI."""
from pathlib import Path
import math
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.document_view import validate_document_view
from UI.model.view_projection import project_camera
from UI.model.viewport_layout import (viewport_at_pixel, viewport_camera_defaults,
                                      viewport_panes, viewport_pixel)


_CAMERA = {'position': [8., 4., 7.], 'focal': [2., 1., 0.], 'up': [0., 0., 1.],
           'parallel': False, 'scale': 9., 'angle': 35.}


class ViewportLayoutGeometryTest(unittest.TestCase):
    def test_quad_has_stable_layout_and_reuses_model_pane_identity(self):
        quad = viewport_panes('quad')
        self.assertEqual([pane.key for pane in quad], ['top', 'model', 'front', 'right'])
        self.assertEqual(viewport_panes('single')[0].key, quad[1].key)
        self.assertEqual(viewport_panes('single')[0].bounds, (0., 0., 1., 1.))
        for bad in [None, 'four-quadrants', [], 4]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                viewport_panes(bad)

    def test_every_framebuffer_pixel_has_exactly_one_pane_on_odd_or_even_sizes(self):
        for size in [(9, 7), (10, 4), (1, 1)]:
            width, height = size
            panes = viewport_panes('quad')
            for x in range(width):
                for y in range(height):
                    point = (x + .5) / width, (y + .5) / height
                    matches = [p for p in panes if p.contains(point)]
                    self.assertEqual(len(matches), 1)
                    self.assertEqual(viewport_at_pixel('quad', (x, y), size), matches[0])
        self.assertEqual(viewport_at_pixel('quad', (4, 3), (9, 7)).key, 'model')

    def test_pointer_respects_framebuffer_scaling_and_vertical_orientation(self):
        logical, physical = (760, 420), (950, 525)
        for point, expected in [((0, 0), 'top'), ((759, 0), 'model'),
                                ((0, 419), 'front'), ((759, 419), 'right')]:
            pixel = viewport_pixel(point, logical, physical)
            self.assertEqual(viewport_at_pixel('quad', pixel, physical).key, expected)
        self.assertEqual(viewport_pixel((1., 1.), logical, physical), (1, 523))
        for bad in [(-1., 100.), (20., -1.), (0., 420.), (760., 0.), (math.nan, 2.)]:
            self.assertIsNone(viewport_pixel(bad, logical, physical))
        self.assertIsNone(viewport_pixel((0., 0.), logical, (0, 0)))
        self.assertIsNone(viewport_at_pixel('quad', (0, 0), (0, 0)))

    def test_document_views_validate_pane_names_layout_and_all_camera_values(self):
        poses = viewport_camera_defaults('quad', _CAMERA)
        viewports = {'layout': 'quad', 'active': 'top', 'poses': poses}
        self.assertEqual(validate_document_view({'viewports': viewports})['viewports'], viewports)
        self.assertNotIn('viewports', validate_document_view({'viewports': {}}))
        for bad in [
            {'layout': 'single', 'active': 'model', 'poses': poses},
            {**viewports, 'active': 'missing'},
            {**viewports, 'poses': {'model': poses['model']}},
            {**viewports, 'poses': {**poses, 'front': {**poses['front'], 'scale': math.inf}}},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_document_view({'viewports': bad})

    def test_auxiliary_poses_are_independent_but_share_the_seed_center_and_scale(self):
        defaults = viewport_camera_defaults('quad', _CAMERA, aspect=1.5, horizontal_angle=True)
        self.assertEqual(defaults['model'], _CAMERA)
        converted = project_camera(_CAMERA, True, aspect=1.5, horizontal_angle=True)
        for pane in viewport_panes('quad'):
            if pane.default_axes is None:
                continue
            pose = defaults[pane.key]
            self.assertIsNot(pose['focal'], _CAMERA['focal'])
            self.assertEqual(pose['focal'], _CAMERA['focal'])
            self.assertTrue(pose['parallel'])
            self.assertAlmostEqual(pose['scale'], converted['scale'])
            axes, up = pane.default_axes
            distance = math.dist(pose['position'], pose['focal'])
            actual = [(position - focal) / distance for position, focal in zip(pose['position'], pose['focal'])]
            self.assertEqual(actual, list(axes))
            self.assertEqual(pose['up'], list(up))
        defaults['top']['focal'][0] = 4.
        self.assertEqual(defaults['right']['focal'], _CAMERA['focal'])


if __name__ == '__main__':
    unittest.main()
