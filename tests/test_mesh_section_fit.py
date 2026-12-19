"""Bound the deviation from a mesh section interval and keep exact editable output."""
import math
import unittest

import numpy as np

from UI.model.document_mesh_section import mesh_section_features
from UI.model.feature_graph import FeatureGraph
from UI.model.mesh_section_fit import fit_mesh_section_curve, section_interval


class MeshSectionFitTest(unittest.TestCase):
    def test_line_fits_ordered_interval_and_refuses_excess_error_or_reversal(self):
        points = np.asarray([[0., 0.], [2., .025], [4., 0.], [5., 3.]])
        line = fit_mesh_section_curve(points, 0, 2, 'line', .05)
        self.assertEqual(line.points, ((0., 0.), (4., 0.)))
        self.assertAlmostEqual(line.deviation, .025)
        with self.assertRaisesRegex(ValueError, 'exceeds'):
            fit_mesh_section_curve(points, 0, 3, 'line', .05)
        backwards = np.asarray([[0., 0.], [4., 0.], [3., 0.], [5., 0.]])
        with self.assertRaisesRegex(ValueError, 'doubles back'):
            fit_mesh_section_curve(backwards, 0, 3, 'line', .05)

    def test_arc_limits_error_over_chords_and_creates_editable_sketch_entity(self):
        theta = np.linspace(0., math.pi / 2., 9)
        points = 10. * np.column_stack((np.cos(theta), np.sin(theta)))
        arc = fit_mesh_section_curve(points, 0, 8, 'arc', .06)
        self.assertAlmostEqual(arc.deviation, 10. * (1. - math.cos(math.pi / 32.)))
        with self.assertRaisesRegex(ValueError, 'exceeds'):
            fit_mesh_section_curve(points, 0, 8, 'arc', .01)
        datum, sketch = mesh_section_features('Section', 'XY', 0., (points,), fit=arc)
        self.assertTrue(sketch.parameters['entities'][0]['construction'])
        self.assertEqual(sketch.parameters['entities'][1], {
            'type': 'arc', 'points': ['fit_start', 'fit_end', 'fit_mid']})
        graph = FeatureGraph([datum, sketch])
        self.assertIn(sketch.id, graph.results)

    def test_arc_uses_the_whole_section_not_an_outlying_middle_vertex(self):
        theta = np.linspace(-math.pi / 2., math.pi / 2., 25)
        points = 10. * np.column_stack((np.cos(theta), np.sin(theta)))
        points[len(points) // 2, 0] += .24
        shift = np.array([4.3e5, -6.2e5])
        fit = fit_mesh_section_curve(points + shift, 0, len(points) - 1, 'arc', .18)
        start, end, mid = np.asarray(fit.points) - shift
        np.testing.assert_allclose((start, end), points[[0, -1]], atol=1.e-9)
        self.assertLess(mid[0], 10.2)
        self.assertLess(fit.deviation, .18)
        self.assertGreater(fit.deviation, .10)
        # Reconstruct the native arc circle from its three defining points.
        # Independently compare dense samples along every mesh chord.
        center = start + np.linalg.solve(2. * np.array([mid - start, end - start]),
                                         [np.sum((mid - start) ** 2), np.sum((end - start) ** 2)])
        radius = np.linalg.norm(start - center)
        t = np.linspace(0., 1., 101)[None, :, None]
        along_chords = points[:-1, None, :] + t * (points[1:] - points[:-1])[:, None, :]
        errors = np.abs(np.linalg.norm(along_chords - center, axis=2) - radius)
        self.assertLessEqual(errors.max(), fit.deviation + 1.e-8)
        with self.assertRaisesRegex(ValueError, 'exceeds'):
            fit_mesh_section_curve(points, 0, len(points) - 1, 'arc', .08)

    def test_closed_contour_fits_one_editable_circle_and_checks_the_chords(self):
        angles = np.arange(12) * math.tau / 12.
        center = np.array([50700., -88000.])
        vertices = center + 10. * np.column_stack((np.cos(angles), np.sin(angles)))
        path = np.vstack((vertices, vertices[0]))
        expected_error = 5. * (1. - math.cos(math.pi / 12.))
        for loop in (path, path[::-1]):
            fit = fit_mesh_section_curve(loop, None, None, 'circle', .2)
            np.testing.assert_allclose(fit.points[0], center, atol=1.e-9, rtol=0.)
            self.assertAlmostEqual(fit.deviation, expected_error)
            self.assertAlmostEqual(fit.radius, 10. - expected_error)
            np.testing.assert_array_equal(fit.preview[0], fit.preview[-1])
        with self.assertRaisesRegex(ValueError, 'exceeds'):
            fit_mesh_section_curve(path, None, None, 'circle', .1)
        with self.assertRaisesRegex(ValueError, 'closed section'):
            fit_mesh_section_curve(vertices, None, None, 'circle', .2)
        backwards = path.copy()
        backwards[[4, 5]] = backwards[[5, 4]]
        with self.assertRaisesRegex(ValueError, 'full circle'):
            fit_mesh_section_curve(backwards, None, None, 'circle', .2)
        datum, sketch = mesh_section_features('Round section', 'XY', 0., (path,), fit=fit)
        self.assertTrue(sketch.parameters['entities'][0]['construction'])
        self.assertEqual(sketch.parameters['entities'][1], {
            'type': 'circle', 'center': 'fit_center', 'radius': fit.radius})
        self.assertIn(sketch.id, FeatureGraph([datum, sketch]).results)

    def test_closed_interval_wraps_but_open_interval_refuses_reverse_order(self):
        points = np.asarray([[0., 0.], [1., 0.], [1., 1.], [0., 1.], [0., 0.]])
        np.testing.assert_array_equal(section_interval(points, 3, 1), points[[3, 0, 1]])
        with self.assertRaises(ValueError):
            section_interval(points[:-1], 3, 1)
