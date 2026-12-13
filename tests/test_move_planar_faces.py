from math import radians, tan
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.move_planar_faces import move_planar_faces


class MovePlanarFacesTest(unittest.TestCase):
    def setUp(self):
        self.body = cad.Solid.make_box(10, 8, 6)
        self.top = next(i for i, face in enumerate(self.body.faces()) if face.normal_at().Z > .99)

    def test_world_translation_moves_exact_supports_and_preserves_unselected_body(self):
        other = self.body.translate((30, 0, 0))
        scene = cad.Part([other, self.body])
        indices = [i for i, face in enumerate(scene.faces()) if face.center().X < 12. and
                   (face.normal_at().Z > .99 or face.normal_at().X > .99)]
        result = move_planar_faces(scene, indices, (2., 0., 1.))
        self.assertAlmostEqual(result.solids()[1].volume, 12. * 8. * 7.)
        self.assertTrue(result.solids()[0].is_same(scene.solids()[0]))

    def test_rotation_about_world_pivot_tilts_exact_face_without_moving_other_supports(self):
        result = move_planar_faces(self.body, [self.top], (0., 0., 0.), (12., 0., 0.), (5., 4., 6.))
        expected = 6. + 4. * tan(radians(12.))
        self.assertAlmostEqual(result.bounding_box().max.Z, expected)
        self.assertAlmostEqual(result.volume, self.body.volume)
        self.assertAlmostEqual(result.bounding_box().min.Z, 0.)

    def test_reject_tangential_noop_and_inverted_result(self):
        with self.assertRaisesRegex(ValueError, 'unchanged'):
            move_planar_faces(self.body, [self.top], (1., 0., 0.))
        with self.assertRaisesRegex(ValueError, 'do not enclose|no longer bound'):
            move_planar_faces(self.body, [self.top], (0., 0., -7.))
