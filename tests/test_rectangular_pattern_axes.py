"""Numerical and topology constraints for the Rectangular Pattern basis."""
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.pattern_axis import pattern_direction
from UI.model.transforms import rectangular_pattern


class RectangularPatternAxesTest(unittest.TestCase):
    def test_oblique_directions_are_normalized_without_removing_their_skew(self):
        box = cad.Box(1, 2, 3)
        result = rectangular_pattern(box, 2, 2, 5., -10., (0, 3, 4), (3, 0, 4))
        self.assertEqual(sorted(tuple(round(coordinate, 6) for coordinate in item.center()) for item in result.solids()),
                         [(-6., 0., -8.), (-6., 3., -4.), (0., 0., 0.), (0., 3., 4.)])

    def test_parallel_directions_require_two_active_counts(self):
        box = cad.Box(1, 2, 3)
        with self.assertRaisesRegex(ValueError, 'parallel'):
            rectangular_pattern(box, 2, 2, 5., 6., (0, 1, 0), (0, -2, 0))
        self.assertEqual(len(rectangular_pattern(box, 2, 1, 5., 0., (0, 1, 0), (0, -2, 0)).solids()), 2)

    def test_stale_edge_never_falls_back_to_world_axis(self):
        with self.assertRaises(ValueError):
            pattern_direction({'kind': 'edge', 'index': 1000}, cad.Box(1, 2, 3))
