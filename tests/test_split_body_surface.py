from math import pi
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.split_body_surface import split_body_with_surface


class SplitBodySurfaceTest(unittest.TestCase):
    def setUp(self):
        target = cad.Solid.make_box(10, 8, 6)
        other = target.translate((25, 0, 0))
        self.stock = cad.Part([other, target])

    def test_partial_planar_face_does_not_cut_but_extension_is_exact(self):
        small = cad.Face.make_rect(2, 2, plane=cad.Plane(origin=(5, 4, 3), x_dir=(0, 1, 0), z_dir=(1, 0, 0)))
        with self.assertRaisesRegex(ValueError, 'does not divide'):
            split_body_with_surface(self.stock, 1, small)
        result = split_body_with_surface(self.stock, 1, small, extend=True)
        self.assertEqual(len(result.solids()), 3)
        self.assertMost(result, (240., 240.))

    def test_finite_cylindrical_lateral_sheet_and_its_extension(self):
        full = cad.Solid.make_cylinder(2., 10., plane=cad.Plane(origin=(5, 4, -2)))
        clipped = cad.Solid.make_cylinder(2., 2., plane=cad.Plane(origin=(5, 4, 2)))
        sheet, = [f for f in full.faces() if f.geom_type == cad.GeomType.CYLINDER]
        small, = [f for f in clipped.faces() if f.geom_type == cad.GeomType.CYLINDER]
        exact_inner = pi * 4. * 6.
        for tool, extend in ((sheet, False), (small, True)):
            with self.subTest(extend=extend):
                result = split_body_with_surface(self.stock, 1, tool, extend=extend)
                self.assertMost(result, (exact_inner, 480. - exact_inner))
        with self.assertRaisesRegex(ValueError, 'does not divide'):
            split_body_with_surface(self.stock, 1, small)

    def assertMost(self, result, values):
        self.assertTrue(result.solids()[0].is_same(self.stock.solids()[0]))
        expected = sorted(values)
        volumes = sorted(s.volume for s in result.solids()[1:])
        self.assertEqual(len(volumes), len(expected))
        for actual, required in zip(volumes, expected):
            self.assertAlmostEqual(actual, required, places=6)
