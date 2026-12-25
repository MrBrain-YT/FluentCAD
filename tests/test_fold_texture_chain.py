"""A world-consistent motif follows a verified open fold chain as one draft."""

from unittest import TestCase

import build123d as cad
import numpy as np

from test_face_appearance import face_at, index
from UI.model.fold_texture_chain import fold_route_segments, prepare_fold_texture_chain
from UI.model.fold_texture_transfer import straight_fold_edge


class FoldTextureChainTest(TestCase):
    def setUp(self):
        self.part = cad.Compound([cad.Box(7., 8., 9.), cad.Pos(30., 0., 0.) * cad.Box(7., 8., 9.)])
        self.index = index(self.part, ['Main', 'Other'])
        self.source = face_at(self.part, (0, 0, 1), x=0.)
        self.side = face_at(self.part, (1, 0, 0), x=3.5)
        self.bottom = face_at(self.part, (0, 0, -1), x=0.)
        self.branch = face_at(self.part, (0, 1, 0), x=0.)
        self.separate = face_at(self.part, (0, 0, 1), x=30.)
        self.key = self.index.key(self.source)
        self.style = {'kind': 'grid', 'pitch_mm': 3.1415, 'angle_deg': 27., 'strength': 54}
        colored = self.index.edit([], (self.side, self.bottom), '#346198')
        self.initial = self.index.edit_pattern(colored, (self.source,), self.style)

    def sample_coordinates(self, pattern, face, points):
        xform = self.index.pattern_frame(face)
        r = np.deg2rad(pattern['angle_deg'])
        c, s = np.cos(r), np.sin(r)
        coords = xform.project(points) - (pattern.get('offset_x_mm', 0.), pattern.get('offset_y_mm', 0.))
        return coords @ np.array(((c, -s), (s, c)))

    def test_traces_native_order_and_keeps_continuity_on_both_folds(self):
        result, chosen = prepare_fold_texture_chain(self.index, self.initial, self.key, (self.bottom, self.side))
        self.assertEqual(chosen, (self.source, self.side, self.bottom))
        styles = self.index.resolve_styles(result)
        faces = self.part.faces()
        for a, b in zip(chosen, chosen[1:]):
            self.assertEqual(styles[b]['pattern']['pitch_mm'], self.style['pitch_mm'])
            line = straight_fold_edge(faces[a], faces[b])
            points = line[0] + np.array([.15, .4, .67, .92])[:, None] * (line[1] - line[0])
            np.testing.assert_allclose(self.sample_coordinates(styles[a]['pattern'], a, points),
                                       self.sample_coordinates(styles[b]['pattern'], b, points), atol=1.e-9, rtol=0.)
        self.assertEqual(self.index.resolve(result), {self.side: '#346198', self.bottom: '#346198'})
        self.assertNotIn('pattern', self.index.resolve_styles(self.initial)[self.side])

    def test_branch_disconnected_selection_or_hidden_faces_fail_atomically(self):
        for targets, hidden in (((self.side, self.bottom, self.branch), ()),
                                ((self.side, self.separate), ()), ((self.side, self.bottom), (0,))):
            with self.subTest(targets=targets, hidden=hidden), self.assertRaises(ValueError):
                prepare_fold_texture_chain(self.index, self.initial, self.key, targets, hidden_bodies=hidden)
        self.assertNotIn('pattern', self.index.resolve_styles(self.initial)[self.side])

    def test_occupied_chain_member_demands_replacement_for_the_whole_draft(self):
        initial = self.index.edit_pattern(self.initial, (self.bottom,), {**self.style, 'pitch_mm': 5.})
        with self.assertRaisesRegex(ValueError, 'already'):
            prepare_fold_texture_chain(self.index, initial, self.key, (self.side, self.bottom))
        draft, _ = prepare_fold_texture_chain(self.index, initial, self.key, (self.side, self.bottom),
                                               replace_existing=True)
        self.assertEqual(self.index.resolve_styles(draft)[self.bottom]['pattern']['pitch_mm'], 3.1415)
        self.assertEqual(self.index.resolve_styles(initial)[self.bottom]['pattern']['pitch_mm'], 5.)

    def test_image_pixels_and_world_coordinates_are_continuous_through_both_hinges(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        from test_face_image_texture import _source_image
        from UI.model.planar_image_pattern import image_pattern, import_face_image

        with TemporaryDirectory() as directory:
            source = Path(directory) / 'portable.png'
            _source_image(source)
            pattern = image_pattern(import_face_image(source), width=5.703, x=.75, y=-.92, angle=36.75, strength=65)
        entries = self.index.edit_pattern([], (self.source,), pattern)
        draft, route = prepare_fold_texture_chain(self.index, entries, self.key, (self.bottom, self.side))
        faces = self.part.faces()
        styles = self.index.resolve_styles(draft)
        for a, b in zip(route, route[1:]):
            lhs, rhs = styles[a]['pattern'], styles[b]['pattern']
            self.assertEqual(rhs['image'], pattern['image'])
            self.assertEqual(rhs['width_mm'], pattern['width_mm'])
            self.assertEqual(rhs['strength'], 65)
            line = straight_fold_edge(faces[a], faces[b])
            points = line[0] + np.array([.12, .44, .77, .91])[:, None] * (line[1] - line[0])
            np.testing.assert_allclose(self.sample_coordinates(lhs, a, points),
                                       self.sample_coordinates(rhs, b, points), atol=1.e-9, rtol=0.)


    def test_visual_route_reuses_exact_hinges_in_reviewed_order(self):
        _, route = prepare_fold_texture_chain(self.index, self.initial, self.key, (self.bottom, self.side))
        vertices = fold_route_segments(self.index, route)
        expected = [straight_fold_edge(self.part.faces()[first], self.part.faces()[second])
                    for first, second in zip(route, route[1:])]
        np.testing.assert_allclose(vertices, expected, rtol=0., atol=1.e-12)
        self.assertEqual(len(vertices), 2)
        with self.assertRaisesRegex(ValueError, 'visible'):
            fold_route_segments(self.index, route, (0,))
        with self.assertRaises(ValueError):
            fold_route_segments(self.index, (self.source, self.bottom, self.side))
        with self.assertRaises(ValueError):
            fold_route_segments(self.index, (self.source, self.bottom, self.bottom))
