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

    def test_closed_interval_wraps_but_open_interval_refuses_reverse_order(self):
        points = np.asarray([[0., 0.], [1., 0.], [1., 1.], [0., 1.], [0., 0.]])
        np.testing.assert_array_equal(section_interval(points, 3, 1), points[[3, 0, 1]])
        with self.assertRaises(ValueError):
            section_interval(points[:-1], 3, 1)
