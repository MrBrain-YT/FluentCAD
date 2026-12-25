"""Separate exact viewport commands preserve the fields not being edited."""

from types import SimpleNamespace
from unittest import TestCase

from UI.model.procedural_texture_alignment import align_pattern_without_rescale, reposition_pattern_origin
from UI.model.texture_placement import TextureAnchor


class ProceduralAlignmentTest(TestCase):
    def setUp(self):
        self.frame = SimpleNamespace(mapping=None, full=False)
        self.recipe = {'kind': 'stripes', 'pitch_mm': 3.14159265359, 'angle_deg': 12.71828, 'strength': 73}
        self.first = TextureAnchor((1., 2., 0.), (1., 2.))
        self.second = TextureAnchor((1., 6., 0.), (1., 6.))

    def test_two_point_alignment_preserves_the_precalibrated_pitch(self):
        result = align_pattern_without_rescale(self.frame, self.recipe, self.first, self.second)
        self.assertEqual(result, {**self.recipe, 'angle_deg': 90., 'offset_x_mm': 1., 'offset_y_mm': 2.})

    def test_single_point_moves_only_the_phase(self):
        result = reposition_pattern_origin(self.frame, self.recipe, self.first)
        self.assertEqual(result, {**self.recipe, 'offset_x_mm': 1., 'offset_y_mm': 2.})
        self.assertNotIn('offset_x_mm', self.recipe)

    def test_mismatched_native_chart_is_not_used_for_an_origin_change(self):
        with self.assertRaises(ValueError):
            reposition_pattern_origin(SimpleNamespace(mapping='cylinder'), self.recipe, self.first)
