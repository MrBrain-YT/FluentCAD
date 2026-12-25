"""A stripe or decal continues exactly across a native straight hinge edge."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import numpy as np

from test_face_appearance import face_at, index
from test_face_image_texture import _source_image
from UI.model.fold_texture_transfer import (matching_fold_edge, straight_fold_edge, texture_across_straight_fold,
                                           unfold_target_texture_chart)
from UI.model.planar_image_pattern import image_pattern, import_face_image


class FoldTextureTransferTest(TestCase):
    def setUp(self):
        self.part = cad.Box(6., 7., 8.)
        native = index(self.part, ['sheet'])
        self.top = self.part.faces()[face_at(self.part, (0, 0, 1))]
        self.side = self.part.faces()[face_at(self.part, (1, 0, 0))]
        self.a = native.pattern_frame(face_at(self.part, (0, 0, 1)))
        self.b = native.pattern_frame(face_at(self.part, (1, 0, 0)))

    def assert_continuous(self, before, after):
        line = straight_fold_edge(self.top, self.side)
        points = line[0] + np.linspace(.05, .95, 11)[:, None] * (line[1] - line[0])
        def image_local(frame, settings):
            uv = frame.project(points) - (settings.get('offset_x_mm', 0.), settings.get('offset_y_mm', 0.))
            angle = np.deg2rad(settings['angle_deg'])
            c, s = np.cos(angle), np.sin(angle)
            return uv @ np.array(((c, -s), (s, c)))
        np.testing.assert_allclose(image_local(self.a, before), image_local(self.b, after), atol=2.e-10, rtol=0.)
        folded = unfold_target_texture_chart(self.a, self.b, line)
        np.testing.assert_allclose(folded.project(points), self.b.project(points), atol=2.e-10, rtol=0.)

    def test_grid_continuity_preserves_exact_pitch_at_every_probe_on_the_fold(self):
        before = {'kind': 'grid', 'pitch_mm': 2.713, 'angle_deg': 39., 'strength': 67}
        after = texture_across_straight_fold(self.top, self.side, self.a, self.b, before)
        self.assertEqual(after['pitch_mm'], before['pitch_mm'])
        self.assert_continuous(before, after)

    def test_image_keeps_same_embedded_pixels_and_width_across_the_fold(self):
        with TemporaryDirectory() as folder:
            image = Path(folder) / 'fixture.png'
            _source_image(image)
            before = image_pattern(import_face_image(image), width=3.729, x=.654, y=-.84, angle=11.)
        after = texture_across_straight_fold(self.top, self.side, self.a, self.b, before)
        self.assertEqual(after['image'], before['image'])
        self.assertEqual(after['width_mm'], before['width_mm'])
        self.assert_continuous(before, after)

    def test_disconnected_faces_and_parallel_chart_do_not_invent_a_shared_fold(self):
        offset_side = cad.Pos(0., 0., -20.) * self.side
        with self.assertRaisesRegex(ValueError, 'shared'):
            straight_fold_edge(self.top, offset_side)
        with self.assertRaisesRegex(ValueError, 'non-parallel'):
            unfold_target_texture_chart(self.a, self.a, straight_fold_edge(self.top, self.side))


    def test_fold_edge_review_rejects_conflicting_full_edges_and_does_not_extend_a_partial_match(self):
        horizontal = np.array(((0., 0., 0.), (4., 0., 0.)))
        vertical = np.array(((0., 0., 0.), (0., 4., 0.)))
        partial = np.array(((0., 0., 0.), (3., 0., 0.)))
        extension = np.array(((0., 0., 0.), (7., 0., 0.)))
        self.assertIsNone(matching_fold_edge((horizontal,), (partial, extension)))
        self.assertIs(matching_fold_edge((horizontal,), (horizontal[::-1],)), horizontal)
        with self.assertRaisesRegex(ValueError, 'multiple'):
            matching_fold_edge((horizontal, vertical), (horizontal[::-1], vertical[::-1]))
        with self.assertRaisesRegex(ValueError, 'multiple'):
            matching_fold_edge((horizontal,), (horizontal, horizontal.copy()))
