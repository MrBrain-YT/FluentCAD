"""Boundary and type regressions for the optional mesh export quality gate."""
import math
import unittest

import numpy as np

from UI.model.mesh_export_quality import (MAX_ASPECT_RATIO, MAX_EDGE_LENGTH_MM, MIN_ASPECT_RATIO,
                                          MIN_EDGE_LENGTH_MM, quality_options)


class MeshExportQualityOptionsTest(unittest.TestCase):
    def test_none_disables_each_limit_independently(self):
        self.assertEqual(quality_options(None, None), (None, None))
        self.assertEqual(quality_options(None, 2.), (None, 2.))
        self.assertEqual(quality_options(1.5, None), (1.5, None))

    def test_exact_bounds_are_accepted_for_float_and_int(self):
        for edge in (MIN_EDGE_LENGTH_MM, MAX_EDGE_LENGTH_MM, int(MAX_EDGE_LENGTH_MM)):
            with self.subTest(max_edge_length=edge):
                self.assertEqual(quality_options(edge, None), (edge, None))
        for aspect in (MIN_ASPECT_RATIO, MAX_ASPECT_RATIO, int(MAX_ASPECT_RATIO)):
            with self.subTest(max_aspect_ratio=aspect):
                self.assertEqual(quality_options(None, aspect), (None, aspect))
        self.assertEqual(quality_options(MIN_EDGE_LENGTH_MM, MIN_ASPECT_RATIO),
                         (MIN_EDGE_LENGTH_MM, MIN_ASPECT_RATIO))
        self.assertEqual(quality_options(MAX_EDGE_LENGTH_MM, MAX_ASPECT_RATIO),
                         (MAX_EDGE_LENGTH_MM, MAX_ASPECT_RATIO))

    def test_values_just_inside_the_bounds_are_accepted(self):
        edge_low = math.nextafter(MIN_EDGE_LENGTH_MM, math.inf)
        edge_high = math.nextafter(MAX_EDGE_LENGTH_MM, -math.inf)
        aspect_low = math.nextafter(MIN_ASPECT_RATIO, math.inf)
        aspect_high = math.nextafter(MAX_ASPECT_RATIO, -math.inf)
        self.assertEqual(quality_options(edge_low, aspect_low), (edge_low, aspect_low))
        self.assertEqual(quality_options(edge_high, aspect_high), (edge_high, aspect_high))

    def test_out_of_range_values_raise_the_field_message(self):
        cases = [
            (0., None, 'Maximum edge length must be'),
            (-.3, None, 'Maximum edge length must be'),
            (math.nextafter(MIN_EDGE_LENGTH_MM, -math.inf), None, 'Maximum edge length must be'),
            (math.nextafter(MAX_EDGE_LENGTH_MM, math.inf), None, 'Maximum edge length must be'),
            (MAX_EDGE_LENGTH_MM + 1., None, 'Maximum edge length must be'),
            (None, 1., 'Aspect ratio must be'),
            (None, 0., 'Aspect ratio must be'),
            (None, -2., 'Aspect ratio must be'),
            (None, math.nextafter(MIN_ASPECT_RATIO, -math.inf), 'Aspect ratio must be'),
            (None, math.nextafter(MAX_ASPECT_RATIO, math.inf), 'Aspect ratio must be'),
            (None, MAX_ASPECT_RATIO + 1., 'Aspect ratio must be'),
        ]
        for edge, aspect, message in cases:
            with self.subTest(max_edge_length=edge, max_aspect_ratio=aspect):
                with self.assertRaisesRegex(ValueError, message):
                    quality_options(edge, aspect)

    def test_bool_is_rejected_even_inside_the_numeric_range(self):
        for value in (True, False):
            with self.subTest(max_edge_length=value):
                with self.assertRaisesRegex(ValueError, 'Maximum edge length must be'):
                    quality_options(value, None)
            with self.subTest(max_aspect_ratio=value):
                with self.assertRaisesRegex(ValueError, 'Aspect ratio must be'):
                    quality_options(None, value)

    def test_non_finite_values_are_rejected(self):
        for value in (math.inf, -math.inf, math.nan):
            with self.subTest(max_edge_length=value):
                with self.assertRaisesRegex(ValueError, 'Maximum edge length must be'):
                    quality_options(value, None)
            with self.subTest(max_aspect_ratio=value):
                with self.assertRaisesRegex(ValueError, 'Aspect ratio must be'):
                    quality_options(None, value)

    def test_non_plain_numeric_types_are_rejected(self):
        for value in ('2.5', b'2.5', [2.5], (2.5,), {'mm': 2.5}, complex(2.5, 0.),
                      np.float64(2.5), np.int64(3), np.bool_(True)):
            with self.subTest(max_edge_length=value):
                with self.assertRaisesRegex(ValueError, 'Maximum edge length must be'):
                    quality_options(value, None)
            with self.subTest(max_aspect_ratio=value):
                with self.assertRaisesRegex(ValueError, 'Aspect ratio must be'):
                    quality_options(None, value)

    def test_valid_pair_passes_through_unchanged_and_repeatably(self):
        options = quality_options(2.5, 2.)
        self.assertEqual(options, (2.5, 2.))
        self.assertIs(type(options[0]), float)
        self.assertIs(type(options[1]), float)
        self.assertEqual(quality_options(2.5, 2.), options)
        self.assertEqual(quality_options(*options), options)


if __name__ == '__main__':
    unittest.main()