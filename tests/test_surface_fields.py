import unittest

import numpy as np

from UI.model.surface_fields import DraftScale, draft_angles, reflected_stripes


class SurfaceFieldsTest(unittest.TestCase):
    def test_signed_draft_invariant_under_rotation_and_pull_reversal(self):
        normals = [(1., 0., 0.), (0., 0., 2.), (0., 0., -3.), (0., 3**.5, 1.)]
        signed = draft_angles(normals, (0., 0., 5.))
        np.testing.assert_allclose(signed, (0., 90., -90., 30.))
        np.testing.assert_allclose(draft_angles(normals, (0., 0., -1.)), -signed)
        rotated = np.asarray(normals)[:, [2, 0, 1]]
        np.testing.assert_allclose(draft_angles(rotated, (1., 0., 0.)), signed)

    def test_palette_saturates_and_preserves_a_distinct_near_zero_band(self):
        palette = DraftScale()
        colors = palette.colors([-90, -3, -0.25, 0., 0.25, 3, 90])
        np.testing.assert_array_equal(colors[0], colors[1])
        np.testing.assert_array_equal(colors[5], colors[6])
        self.assertEqual(len(set(map(tuple, colors[1:6]))), 5)
        for kwargs in ({'low': 12}, {'high': 91}, {'tolerance': 5}, {'low': float('nan')}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                DraftScale(**kwargs)

    def test_reflection_depends_on_camera_and_doubles_normal_rotation(self):
        theta = np.pi / 12
        normals = [(0., 0., 1.), (np.sin(theta), 0., np.cos(theta))]
        phases = reflected_stripes(normals, (0., 0., 1.), (1., 0., 0.), 8)
        np.testing.assert_allclose(phases, (4., 6.))
        panned = reflected_stripes(normals, (1., 0., 1.), (1., 0., 0.), 8)
        self.assertTrue(np.all(panned < phases))
        with self.assertRaises(ValueError):
            reflected_stripes(normals, (0., 0., 0.), (1., 0., 0.), 8)
