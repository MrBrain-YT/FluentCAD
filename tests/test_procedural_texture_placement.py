"""A procedural repeat has exact native pitch, direction and phase origin."""

import math
from types import SimpleNamespace
from unittest import TestCase

from UI.model.procedural_texture_placement import fit_pattern_repeat
from UI.model.texture_placement import TextureAnchor


def anchor(x, y, longitude=None):
    return TextureAnchor((x, y, 0.), (x, y), longitude)


class ProceduralPlacementTest(TestCase):
    def setUp(self):
        self.plane = SimpleNamespace(mapping=None, full=False)
        self.recipe = {'kind': 'grid', 'pitch_mm': 1.7, 'angle_deg': 30., 'strength': 38}

    def test_origin_and_oriented_repeat_are_preserved_without_rounding(self):
        a = anchor(-2.375, 1.125)
        b = anchor(.625, 5.125)
        result = fit_pattern_repeat(self.plane, self.recipe, a, b)
        self.assertEqual(result['pitch_mm'], 5.)
        self.assertEqual(result['angle_deg'], math.degrees(math.atan2(4, 3)))
        self.assertEqual((result['offset_x_mm'], result['offset_y_mm']), a.chart)
        self.assertEqual((result['kind'], result['strength']), ('grid', 38))
        self.assertNotIn('offset_x_mm', self.recipe)

    def test_no_zero_width_out_of_range_phase_or_seam_crossing(self):
        with self.assertRaises(ValueError):
            fit_pattern_repeat(self.plane, self.recipe, anchor(0, 0), anchor(.01, 0))
        with self.assertRaises(ValueError):
            fit_pattern_repeat(self.plane, self.recipe, anchor(1001, 0), anchor(999, 0))
        cylinder = SimpleNamespace(mapping='cylinder', full=True, width=10.)
        mapped = {**self.recipe, 'mapping': 'cylinder'}
        with self.assertRaisesRegex(ValueError, 'seam'):
            fit_pattern_repeat(cylinder, mapped, anchor(-4.8, .3, .1), anchor(4.8, .3, 6.1))
