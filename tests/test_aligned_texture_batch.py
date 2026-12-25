"""Exact multi-face texture alignment is staged as one all-or-nothing change."""

from unittest import TestCase

import build123d as cad

from test_face_appearance import face_at, index
from UI.model.aligned_texture_batch import prepare_aligned_texture_batch


class AlignedTextureBatchTest(TestCase):
    def setUp(self):
        model = cad.Compound([cad.Pos(x, 0., 0.) * cad.Box(4., 5., 6.) for x in (0., 9., 18.)])
        self.index = index(model, ['A', 'B', 'C'])
        self.source, self.b, self.c = (face_at(model, (0, 0, 1), x=x) for x in (0., 9., 18.))
        self.vertical = face_at(model, (1, 0, 0), x=20.)
        self.key = self.index.key(self.source)
        colors = self.index.edit([], (self.b, self.c), '#336699')
        self.pattern = {'kind': 'stripes', 'pitch_mm': 2.319, 'angle_deg': 33., 'strength': 69,
                        'offset_x_mm': .619, 'offset_y_mm': .2}
        self.initial = self.index.edit_pattern(colors, (self.source,), self.pattern)

    def test_one_recipe_keeps_world_origin_across_three_faces(self):
        result, affected = prepare_aligned_texture_batch(self.index, self.initial, self.key, (self.c, self.b))
        self.assertEqual(affected, (self.source, *sorted((self.b, self.c))))
        live = self.index.resolve_styles(result)
        origins = []
        for face in affected:
            row = live[face]['pattern']
            frame = self.index.pattern_frame(face)
            origins.append(tuple(o + u * row['offset_x_mm'] + v * row['offset_y_mm']
                                 for o, u, v in zip(frame.origin, frame.across, frame.along, strict=True)))
        for coordinate in zip(*origins, strict=True):
            self.assertAlmostEqual(max(coordinate), min(coordinate), places=12)
        self.assertEqual(self.index.resolve(result), {self.b: '#336699', self.c: '#336699'})
        self.assertNotIn('pattern', self.index.resolve_styles(self.initial)[self.b])

    def test_one_hidden_or_off_plane_target_never_changes_its_valid_neighbor(self):
        for targets, hidden in (((self.b, self.c), {2}), ((self.b, self.vertical), set()), ((self.b, self.b), set())):
            with self.subTest(targets=targets, hidden=hidden), self.assertRaises(ValueError):
                prepare_aligned_texture_batch(self.index, self.initial, self.key, targets, hidden_bodies=hidden)
            self.assertNotIn('pattern', self.index.resolve_styles(self.initial)[self.b])

    def test_mixed_occupied_selection_requires_explicit_replacement(self):
        start = self.index.edit_pattern(self.initial, (self.b,), {**self.pattern, 'pitch_mm': 5.})
        with self.assertRaisesRegex(ValueError, 'already'):
            prepare_aligned_texture_batch(self.index, start, self.key, (self.b, self.c))
        result, _ = prepare_aligned_texture_batch(self.index, start, self.key, (self.b, self.c), replace_existing=True)
        self.assertEqual(self.index.resolve_styles(result)[self.b]['pattern']['pitch_mm'], 2.319)
        self.assertEqual(self.index.resolve_styles(start)[self.b]['pattern']['pitch_mm'], 5.)
