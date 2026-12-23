"""True native spline cutouts from several disjoint planar sketch polygons."""

from itertools import permutations
import unittest

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT

from UI.model.surface_body import SurfaceBody
from UI.model.trim_polynomial_spline_polygon import trim_polynomial_with_polygon, trim_polynomial_with_polygons
from test_polygonal_spline_range import boxed_surface, original
from test_round_face_modifications import _brep
from test_trim_polynomial_spline_polygon import integrated_area, polygon, state


def rectangle(x0, y0, x1, y1, z=4.):
    return polygon(((x0, y0), (x1, y0), (x1, y1), (x0, y1)), z)


class MultiPolynomialSplineTrimTest(unittest.TestCase):
    def test_three_projected_polygons_preserve_shared_basis_and_exact_removed_area(self):
        source = SurfaceBody(boxed_surface(True))
        cutters = (rectangle(1., 1., 2.5, 2.1), rectangle(3.1, 3.2, 5.2, 4.8, z=7.),
                   polygon(((6., 1.5), (8., 2.), (7., 3.))))
        before = _brep(source.face)
        original_area = integrated_area(source.face)
        removed_area = sum(integrated_area(trim_polynomial_with_polygon(source, tool, 'keep').face)
                           for tool in cutters)
        sealed = [trim_polynomial_with_polygons(source, group, 'remove').face for group in permutations(cutters)]
        support = BRep_Tool.Surface_s(source.face.wrapped)
        reference = tuple(tuple(wire.center()) for wire in sealed[0].inner_wires())
        for cut in sealed:
            self.assertTrue(cut.is_valid)
            self.assertEqual(len(cut.inner_wires()), 3)
            for center, wire in zip(reference, cut.inner_wires(), strict=True):
                self.assertLess((wire.center() - cad.Vector(center)).length, 1.e-8)
            self.assertAlmostEqual(original_area - integrated_area(cut), removed_area, places=7)
            self.assertEqual(state(cut, .15, .2), TopAbs_OUT)
            self.assertEqual(state(cut, .4, .5), TopAbs_OUT)
            self.assertEqual(state(cut, .55, .65), TopAbs_IN)
            retained = BRep_Tool.Surface_s(cut.wrapped)
            for u, v in ((.14, .3), (.43, .49), (.76, .21), (.75, .7)):
                self.assertLess(support.Value(u, v).Distance(retained.Value(u, v)), 1.e-8)
        self.assertEqual(_brep(source.face), before)

    def test_intersection_touch_nesting_and_near_contact_rejected(self):
        source = original(False)
        tool = rectangle(2., 2., 4., 4.)
        invalid = (
            rectangle(3., 3., 6., 5.),                   # overlapping area
            rectangle(4., 2.5, 5., 4.),                 # shared edge
            rectangle(4., 4., 5., 5.),                  # shared vertex
            rectangle(2.2, 2.3, 3.2, 3.5),              # nested hole
            rectangle(2., 2., 4., 4., z=8.),            # identical projection
            rectangle(4.000001, 2.5, 5., 4.),           # under certified clearance
        )
        for other in invalid:
            with self.subTest(center=tuple(other.center())), self.assertRaisesRegex(ValueError, 'must not'):
                trim_polynomial_with_polygons(source, (tool, other), 'remove')
        with self.assertRaisesRegex(ValueError, 'strictly inside'):
            trim_polynomial_with_polygons(source, (tool, rectangle(-.5, 2., 1., 3.)), 'remove')
        with self.assertRaisesRegex(ValueError, 'one to eight'):
            trim_polynomial_with_polygons(source, (tool,) * 9, 'remove')
        with self.assertRaisesRegex(ValueError, 'one profile to keep'):
            trim_polynomial_with_polygons(source, (tool, invalid[0]), 'keep')

    def test_gap_can_be_proven_even_with_overlapping_uv_bounding_boxes(self):
        source = SurfaceBody(boxed_surface(False))
        lower = polygon(((2., 2.), (6., 2.), (2., 5.)))
        upper = polygon(((5.7, 3.5), (5.7, 5.), (3.8, 5.)))
        result = trim_polynomial_with_polygons(source, (lower, upper), 'remove').face
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.inner_wires()), 2)

    def test_rotated_reversed_surface_uses_original_orientation(self):
        source = original(False)
        selection = (rectangle(2., 2., 4., 3.), rectangle(5., 4., 6.5, 5.7))
        pose = cad.Location((-9., 2., 1.), (31., -26., 14.))
        moved = SurfaceBody(-source.face.moved(pose))
        result = trim_polynomial_with_polygons(moved, tuple(face.moved(pose) for face in selection), 'remove')
        expected = trim_polynomial_with_polygons(source, selection, 'remove')
        self.assertEqual(result.face.wrapped.Orientation(), moved.face.wrapped.Orientation())
        self.assertAlmostEqual(integrated_area(result.face), integrated_area(expected.face), places=7)
