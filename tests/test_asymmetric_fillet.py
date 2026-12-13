from math import pi
from pathlib import Path
import sys
import unittest

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.asymmetric_fillet import asymmetric_fillet


def from_box(stock):
    edge = next(i for i, e in enumerate(stock.edges()) if abs(e.length - 6.) < 1e-8
                and abs(e.center().X) < 1e-8 and abs(e.center().Y) < 1e-8)
    first, second = (next(i for i, f in enumerate(stock.faces())
                          if f.normal_at().dot(normal) > .9999 and f.center().X < 11)
                     for normal in (cad.Vector(0, -1, 0), cad.Vector(-1, 0, 0)))
    return edge, first, second


class AsymmetricFilletTest(unittest.TestCase):
    def assert_shape(self, first, second, *, swap=False):
        stock = cad.Solid.make_box(10, 8, 6)
        edge, low_y, low_x = from_box(stock)
        result = asymmetric_fillet(stock, edge, low_x if swap else low_y, first, second)
        self.assertAlmostEqual(stock.volume - result.volume, 6 * first * second * (1 - pi / 4))
        end = next(face for face in result.faces()
                   if face.geom_type == cad.GeomType.PLANE and face.normal_at().Z > .999)
        transition = next(e for e in end.edges() if e.geom_type in (cad.GeomType.ELLIPSE, cad.GeomType.CIRCLE))
        points = tuple(sorted(tuple(v)[:2] for v in map(cad.Vector, transition.vertices())))
        major, minor = (second, first) if swap else (first, second)
        for actual, expected in zip(points, ((0, minor), (major, 0))):
            self.assertAlmostEqual(actual[0], expected[0])
            self.assertAlmostEqual(actual[1], expected[1])
        return result

    def test_exact_tangent_quarter_ellipse_both_orders_and_both_first_faces(self):
        for first, second in ((1.5, 2.5), (2.5, 1.5), (2., 2.)):
            for swap in (False, True):
                with self.subTest(first=first, second=second, swap=swap):
                    self.assert_shape(first, second, swap=swap)

    def test_rejects_protrusion_through_band_and_oversized_setback(self):
        stock = cad.Solid.make_box(10, 8, 6)
        edge, first, _ = from_box(stock)
        with self.assertRaisesRegex(ValueError, 'fully supported'):
            asymmetric_fillet(stock, edge, first, 20., 2.)
        cylinder = cad.Solid.make_cylinder(4., 7.)
        with self.assertRaisesRegex(ValueError, 'convex edge'):
            asymmetric_fillet(cylinder, 0, 0, 1., 2.)

    def test_unrelated_stock_is_retained_and_ordered(self):
        stock = cad.Solid.make_box(10, 8, 6)
        other = cad.Solid.make_box(10, 8, 6, cad.Plane(origin=(30, 0, 0)))
        part = cad.Part([other, stock])
        edge, first, _ = from_box(part)
        result = asymmetric_fillet(part, edge, first, 1., 2.)
        self.assertTrue(result.solids()[0].is_same(part.solids()[0]))
        self.assertLess(result.solids()[1].volume, stock.volume)
