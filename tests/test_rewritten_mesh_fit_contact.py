"""Bounded geometric kernels reconstructed from the available archive."""
from fractions import Fraction
import math
import unittest

import build123d as cad
import numpy as np

from UI.model.box_translation_contact import _contact_for_slabs, exact_box_bounds
from UI.model.document_mesh_cylinder import _fit_circle
from UI.model.document_mesh_prism_offset import _signed_volume
from UI.model.oriented_box_contact import oriented_box


class RewrittenMeshFitContactTest(unittest.TestCase):
    def test_box_witness_refuses_almost_cardinal_rotation_for_root_contact(self):
        body = cad.Solid.make_box(4., 5., 6.)
        self.assertEqual(exact_box_bounds(body), ((0., 0., 0.), (4., 5., 6.)))
        turned = body.moved(cad.Rot(0., 0., .005))
        self.assertEqual(len(oriented_box(turned).axes), 3)
        with self.assertRaisesRegex(ValueError, 'world'):
            exact_box_bounds(turned)

    def test_strict_slabs_allow_grazing_or_touch_at_terminal_station(self):
        interval = _contact_for_slabs(((2, 6, 4), (-1, 1, 0), (-1, 1, 0))).overlap
        self.assertEqual(interval.start, Fraction(1, 2))
        self.assertFalse(interval.includes_start)
        self.assertTrue(interval.includes_end)
        self.assertIsNone(_contact_for_slabs(((2, 6, 2), (-1, 1, 0), (-1, 1, 0))).overlap)
        self.assertIsNone(_contact_for_slabs(((2, 6, 4), (0, 1, 0), (-1, 1, 0))).overlap)

    def test_circle_and_volume_precondition_and_preserve_physical_scale(self):
        theta = np.arange(8) * math.tau / 8.
        circle = np.column_stack((np.cos(theta), np.sin(theta))) * 12. + [50000., -90000.]
        center, radius, residual, _ = _fit_circle(circle)
        np.testing.assert_allclose(center, [50000., -90000.])
        self.assertAlmostEqual(radius, 12.)
        self.assertLess(residual, 1.e-8)
        with self.assertRaisesRegex(ValueError, 'reliably'):
            _fit_circle([(0, 0), (1, 0), (2, 0), (3, 0)])
        tetra = np.array([(20, 10, -4), (21, 10, -4), (20, 11, -4), (20, 10, -3)])
        faces = [(0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)]
        self.assertAlmostEqual(_signed_volume(tetra, faces, tetra[0]), 1. / 6.)
