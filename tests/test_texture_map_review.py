"""Existing exact texture controls never silently switch the edited face/recipe."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad

from test_face_appearance import face_at, index
from test_face_image_texture import _source_image
from UI.model.planar_image_pattern import image_pattern, import_face_image
from UI.model.texture_map_review import review_texture_map, texture_map_editor


class TextureMapReviewTest(TestCase):
    def setUp(self):
        part = cad.Box(7, 8, 9)
        self.native = index(part, ['part'])
        self.top = face_at(part, (0, 0, 1))
        self.bottom = face_at(part, (0, 0, -1))
        self.stripes = {'kind': 'stripes', 'pitch_mm': 2.718, 'angle_deg': 36., 'strength': 47,
                        'offset_x_mm': 1.22, 'offset_y_mm': -.41}
        with TemporaryDirectory() as directory:
            source = Path(directory) / 'local.png'
            _source_image(source)
            image = import_face_image(source)
        self.texture = image_pattern(image, width=3.64, x=-.3, y=.55, angle=27.)
        records = self.native.edit_pattern([], {self.top}, self.stripes)
        self.records = self.native.edit_pattern(records, {self.bottom}, self.texture)

    def test_resolves_the_preexisting_image_or_pattern_without_erasing_assignment(self):
        for face, kind in ((self.top, 'procedural'), (self.bottom, 'image')):
            review = review_texture_map(self.native, self.records, (face,))
            self.assertEqual((review.body, review.token), self.native.key(face))
            self.assertEqual(texture_map_editor(self.native, self.records, review), kind)
        self.assertEqual(set(self.native.resolve_styles(self.records)), {self.top, self.bottom})

    def test_changed_recipe_or_hidden_face_invalidates_the_review(self):
        review = review_texture_map(self.native, self.records, (self.top,))
        changed = self.native.edit_pattern(self.records, {self.top}, {**self.stripes, 'pitch_mm': 2.8})
        with self.assertRaisesRegex(ValueError, 'texture changed'):
            texture_map_editor(self.native, changed, review)
        with self.assertRaisesRegex(ValueError, 'texture changed'):
            texture_map_editor(self.native, self.records, review, {0})
        self.assertIsNone(review_texture_map(self.native, self.records, (self.top, self.bottom)))
        self.assertIsNone(review_texture_map(self.native, self.records, (-1,)))
