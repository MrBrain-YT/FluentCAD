"""Procedural material geometry is independent of the camera and snapshots."""
from pathlib import Path
import sys
import unittest

import build123d as cad
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.planar_appearance_pattern import (
    planar_pattern_frame, plan_pattern_sampling, sample_planar_pattern, validate_planar_pattern,
)


def settings(**changes):
    return validate_planar_pattern({'kind': 'stripes', 'pitch_mm': 4, 'angle_deg': 0, 'strength': 60, **changes})


class PlanarPatternKernelTest(unittest.TestCase):
    def test_pattern_parameters_reject_non_finite_values_and_bad_types(self):
        self.assertEqual(settings(), {'kind': 'stripes', 'pitch_mm': 4., 'angle_deg': 0., 'strength': 60})
        for key, values in (
                ('kind', ('noise', 'texture.png', ['stripes'])),
                ('pitch_mm', (0, True, '4', float('inf'), float('nan'))),
                ('angle_deg', (181., False, float('inf'), float('nan'))),
                ('strength', (0, 101, 21.2, True))):
            for value in values:
                with self.subTest(key=key,value=value), self.assertRaises(ValueError):
                    settings(**{key: value})
        with self.assertRaises(ValueError):
            settings(image_file='local.png')

    def test_frame_stays_on_body_under_combined_rigid_motion(self):
        body = cad.Box(16, 24, 3).solids()[0]
        face = max(body.faces(), key=lambda f: f.normal_at().Z)
        frame = planar_pattern_frame(face, body)
        points = np.array([tuple(v.center()) for v in face.vertices()])
        projected = frame.project(points)
        self.assertEqual(tuple(np.ptp(projected, axis=0)), (16, 24))
        move = cad.Pos(107, -89, 25) * cad.Rot(71, -19, 44)
        moved_face, moved_body = face.moved(move), body.moved(move)
        moved_frame = planar_pattern_frame(moved_face, moved_body)
        moved_points = np.array([tuple(v.center()) for v in moved_face.vertices()])
        np.testing.assert_allclose(moved_frame.project(moved_points), projected, atol=1.e-9)
        with self.assertRaisesRegex(ValueError, 'flat face'):
            cylinder = cad.Cylinder(4, 3).solids()[0]
            planar_pattern_frame(next(f for f in cylinder.faces() if f.geom_type == cad.GeomType.CYLINDER), cylinder)

    def test_sampling_preserves_physical_pitch_and_rotates_stripes(self):
        uv = [[0, 0], [0, 24], [24, 24], [24, 0]]
        for pitch, repeats in ((4., 6), (8., 3)):
            for angle in (0., 90.):
                style = settings(pitch_mm=pitch, angle_deg=angle)
                plan = plan_pattern_sampling(uv, style)
                image = sample_planar_pattern(plan, style)[2:-2,2:-2]
                axis = 0 if angle == 0. else 1
                profile = image.mean(axis)
                spectrum = np.abs(np.fft.rfft(profile-profile.mean()))
                self.assertEqual(np.argmax(spectrum), repeats)
                self.assertGreater(np.ptp(profile), 50)
                self.assertTrue(np.all(image == (image[0:1,:] if angle == 0. else image[:,0:1])))
                np.testing.assert_allclose(plan.local_pixels([uv[0], uv[2]]),
                                           [[2, 2], [n+2 for n in plan.resolution]])

    def test_large_or_degenerate_face_refuses_instead_of_changing_pitch(self):
        with self.assertRaisesRegex(ValueError, 'Increase the pitch'):
            plan_pattern_sampling([[0, 0], [100., 0], [0, 4.]], settings(pitch_mm=.05))
        for uv in ([[0, 0], [0, 1], [0, 2]], [[0, 0], [1, float('nan')], [1, 2]]):
            with self.assertRaisesRegex(ValueError, 'no finite planar extent'):
                plan_pattern_sampling(uv, settings())

    def test_grid_has_two_orthogonal_frequencies(self):
        style = settings(kind='grid')
        plan = plan_pattern_sampling([[0, 0], [24, 0], [24, 24]], style)
        pixels = sample_planar_pattern(plan, style)[2:-2,2:-2]
        for axis in (0, 1):
            profile = pixels.mean(axis=axis)
            self.assertEqual(np.argmax(np.abs(np.fft.rfft(profile-profile.mean()))), 6)


if __name__ == '__main__':
    unittest.main()
