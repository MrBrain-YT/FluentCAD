from math import pi
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.full_round_cap import full_round_cap


def roles(shape, center_height):
    faces = list(shape.faces())
    return tuple(next(i for i, face in enumerate(faces)
                      if face.geom_type == cad.GeomType.PLANE and abs(face.center().Z - center_height) < .01
                      and face.normal_at().dot(normal) > .9999) for normal in
                 (cad.Vector(0, 0, 1),)) + tuple(next(i for i, face in enumerate(faces)
                                                    if face.geom_type == cad.GeomType.PLANE
                                                    and face.center().Z > center_height - 6.
                                                    and max(v.Z for v in map(cad.Vector, face.vertices())) > center_height - .01
                                                    and face.normal_at().dot(normal) > .9999)
                                                for normal in (cad.Vector(0, 1, 0), cad.Vector(0, -1, 0)))


class FullRoundCapTest(unittest.TestCase):
    def stock(self):
        lower = cad.Solid.make_box(18, 12, 3, cad.Plane(origin=(-4, -2, 0)))
        upper = cad.Solid.make_box(10, 8, 8, cad.Plane(origin=(0, 0, 3)))
        return lower.fuse(upper).clean()

    def test_rounding_preserves_asymmetric_base_and_separate_stock(self):
        stock = self.stock()
        other = cad.Solid.make_box(5, 6, 8, cad.Plane(origin=(40, 0, 0)))
        part = cad.Part([other, stock])
        result = full_round_cap(part, roles(part, 11.))
        self.assertTrue(result.solids()[0].is_same(part.solids()[0]))
        self.assertAlmostEqual(part.volume - result.volume, (32. - 8. * pi) * 10., places=6)
        face, = [f for f in result.solids()[1].faces() if f.geom_type == cad.GeomType.CYLINDER]
        self.assertAlmostEqual(face.radius, 4.)
        self.assertAlmostEqual(face.area, 40. * pi)
        self.assertAlmostEqual(result.solids()[1].bounding_box().size.X, 18.)

    def test_opening_inside_rounding_band_is_rejected(self):
        # The top is still a rectangular face, but the neighboring band's
        # exact planar overlap is reduced by the horizontal blind bore.
        tool = cad.Solid.make_cylinder(.5, 3, cad.Plane(origin=(4, -1, 9), z_dir=(0, 1, 0)))
        stock = self.stock().cut(tool)
        with self.assertRaisesRegex(ValueError, 'rounding band'):
            full_round_cap(stock, roles(stock, 11.))

    def test_blind_hole_below_band_is_not_refilled_or_rebuilt(self):
        stock = self.stock()
        tool = cad.Solid.make_cylinder(.75, 4, cad.Plane(origin=(4, -1, 4.5), z_dir=(0, 1, 0)))
        stock = stock.cut(tool)
        round_result = full_round_cap(stock, roles(stock, 11.))
        self.assertAlmostEqual(stock.volume - round_result.volume, (32. - 8. * pi) * 10.)
        original_hole = next(f for f in stock.faces() if f.geom_type == cad.GeomType.CYLINDER)
        self.assertTrue(any(f.is_same(original_hole) for f in round_result.faces()))
