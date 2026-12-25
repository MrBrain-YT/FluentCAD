"""Exact full-face override removal keeps neighboring layers and catalog assets."""

from dataclasses import replace
from unittest import TestCase

import build123d as cad

from test_face_appearance import face_at, index
from UI.model.appearance_palette import new_swatch_id
from UI.model.face_override_review import (
    face_override_targets_current, remove_face_overrides, review_face_overrides,
)


class FaceOverrideReviewTest(TestCase):
    def setUp(self):
        self.part = cad.Box(5, 6, 7)
        self.native = index(self.part, ['plate'])
        self.top = face_at(self.part, (0, 0, 1))
        self.bottom = face_at(self.part, (0, 0, -1))
        self.side = face_at(self.part, (1, 0, 0))
        self.clear = face_at(self.part, (-1, 0, 0))
        self.color = '#294f95'
        self.asset = new_swatch_id()
        self.pattern = {'kind': 'grid', 'pitch_mm': 2., 'angle_deg': 18., 'strength': 40}
        records = self.native.edit_pattern([], {self.top, self.bottom}, self.pattern)
        records = self.native.edit(records, {self.top}, self.color, swatch=self.asset,
                                   finish={'roughness': 50, 'metalness': 30})
        self.records = self.native.edit(records, {self.side}, '#af3414')

    def test_removes_combined_and_texture_only_rows_in_one_exact_review(self):
        review = review_face_overrides(self.native, self.records, [self.bottom, self.top, self.clear])
        self.assertEqual({target.index for target in review}, {self.top, self.bottom})
        cleared = remove_face_overrides(self.native, self.records, review)
        self.assertEqual(self.native.resolve_styles(cleared),
                         {self.side: self.native.resolve_styles(self.records)[self.side]})
        self.assertEqual(set(self.native.resolve_styles(self.records)), {self.top, self.bottom, self.side})
        self.assertTrue(face_override_targets_current(self.native, review))

    def test_hidden_stale_and_partially_invalid_entries_are_not_a_partial_delete(self):
        with self.assertRaises(ValueError):
            review_face_overrides(self.native, self.records, [self.top, self.side], {0})
        with self.assertRaises(ValueError):
            review_face_overrides(self.native, self.records, [self.top, -1])
        review = review_face_overrides(self.native, self.records, [self.top, self.bottom])
        forged = (replace(review[0], body='different'), *review[1:])
        with self.assertRaises(ValueError):
            remove_face_overrides(self.native, self.records, forged)
        self.assertFalse(face_override_targets_current(self.native, forged))
        self.assertFalse(face_override_targets_current(self.native, review, {0}))
        self.assertFalse(review_face_overrides(self.native, self.records, [self.clear]))
        recolored = self.native.edit(self.records, {self.top}, '#111111')
        with self.assertRaisesRegex(ValueError, 'overrides changed'):
            remove_face_overrides(self.native, recolored, review)
