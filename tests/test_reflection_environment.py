"""Root-oriented, linear-light reflection fields for surface diagnosis."""
from dataclasses import replace
import unittest

import numpy as np

from UI.model.reflection_environment import (EnvironmentSettings, environment_rgb,
                                             reflected_directions, studio_radiance)


class ReflectionFieldTest(unittest.TestCase):
    def test_true_reflection_and_rotation(self):
        np.testing.assert_allclose(reflected_directions((0, 0, 1), (1, 0, 1)),
                                   (-2 ** -.5, 0., 2 ** -.5))
        base = EnvironmentSettings()
        samples = ((0., 1., 0.), (0., 1., 1.), (1., 0., 0.))
        rotated = studio_radiance(samples, replace(base, rotation=90.))
        np.testing.assert_allclose(rotated, studio_radiance(((1., 0., 0.), (1., 0., 1.), (0., -1., 0.)), base))
        np.testing.assert_allclose(studio_radiance(samples, replace(base, rotation=-360.)), studio_radiance(samples, base))

    def test_high_dynamic_range_and_unmirrored_chrome(self):
        base = EnvironmentSettings()
        view = (.3, -.8, .6)
        self.assertGreater(studio_radiance(view, base).max(), 3.)
        np.testing.assert_allclose(studio_radiance(view, replace(base, exposure=2.)),
                                   4 * studio_radiance(view, base))
        self.assertTrue(np.all(environment_rgb(view, base) < 1.))
        neutral = replace(base, mirror=False)
        np.testing.assert_allclose(environment_rgb(view, neutral),
                                   environment_rgb((-1., 4., 0.), replace(neutral, preset='warm', rotation=120.)))

    def test_persistence_strict_values(self):
        settings = EnvironmentSettings('warm', -130., -.15, False, .72)
        self.assertEqual(EnvironmentSettings.load(settings.serialize()), settings)
        for args in ({'rotation': True}, {'rotation': float('nan')}, {'exposure': 4.01}, {'preset': '../outside'},
                     {'mirror': 1}, {'opacity': -.01}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                replace(settings, **args)
        with self.assertRaises(ValueError):
            EnvironmentSettings.load({**settings.serialize(), 'path': 'unexpected'})
