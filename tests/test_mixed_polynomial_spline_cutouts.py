"""Independently certified native conic and polygonal sketch cutouts."""

from itertools import permutations
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve2d
from OCP.GeomAbs import GeomAbs_Ellipse
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT

from UI.model.surface_body import SurfaceBody
from UI.model.trim_polynomial_spline_conic import trim_polynomial_with_conics, trim_polynomial_with_conic
from UI.model.trim_polynomial_spline_polygon import trim_polynomial_with_polygon
from test_multi_polynomial_spline_trim import rectangle
from test_polygonal_spline_range import boxed_surface
from test_trim_polynomial_spline_conic import profile
from test_trim_polynomial_spline_polygon import integrated_area, polygon, state


class MixedSplineTrimTest(unittest.TestCase):
    def test_mixed_sketches_on_distinct_planes_make_three_true_independent_holes(self):
        source = SurfaceBody(boxed_surface(True))
        circle = profile(x=2., y=2., major=.55, minor=.55)
        ellipse = profile(x=6.3, y=5., major=1.25, minor=.5, z=11.)
        punch = rectangle(3.5, 4., 4.6, 5.1)
        area = integrated_area(source.face)
        area -= sum(integrated_area(trim_polynomial_with_conic(source, item, 'keep').face)
                    for item in (circle, ellipse))
        area -= integrated_area(trim_polynomial_with_polygon(source, punch, 'keep').face)
        for ordered in permutations((circle, ellipse, punch)):
            face = trim_polynomial_with_conics(source, ordered, 'remove').face
            self.assertTrue(face.is_valid)
            self.assertEqual(len(face.inner_wires()), 3)
            self.assertEqual(sum(len(wire.edges()) == 1 and BRepAdaptor_Curve2d(
                wire.edges()[0].wrapped, face.wrapped,
            ).GetType() == GeomAbs_Ellipse for wire in face.inner_wires()), 2)
            self.assertAlmostEqual(integrated_area(face), area, places=6)
            self.assertEqual(state(face, .225, .25), TopAbs_OUT)
            self.assertEqual(state(face, .7, .625), TopAbs_OUT)
            self.assertEqual(state(face, .45, .57), TopAbs_OUT)
            self.assertEqual(state(face, .5, .35), TopAbs_IN)

    def test_conic_polygon_separated_by_diagonal_even_when_uv_boxes_overlap(self):
        source = SurfaceBody(boxed_surface(False))
        square = polygon(((3., 3.), (5., 3.), (5., 5.), (3., 5.)))
        # A true circle reaches both x/y intervals, but its distance from the
        # nearest square corner is larger than its radius.
        circle = profile(x=5.6, y=5.6, major=.8, minor=.8)
        cut = trim_polynomial_with_conics(source, (square, circle), 'remove').face
        self.assertTrue(cut.is_valid)
        self.assertEqual(len(cut.inner_wires()), 2)
        tangency = profile(x=5.6, y=5.6, major=.6 * 2**.5, minor=.6 * 2**.5)
        with self.assertRaisesRegex(ValueError, 'strictly separated'):
            trim_polynomial_with_conics(source, (square, tangency), 'remove')

    def test_unordered_mixed_overlaps_nesting_and_shared_boundary_fail_closed(self):
        source = SurfaceBody(boxed_surface(True))
        circle = profile(x=4., y=4., major=1., minor=1.)
        for second in (profile(x=5.6, y=4., major=.7, minor=.7),
                       profile(x=4.1, y=4.3, major=.4, minor=.2),
                       profile(x=6., y=4., major=1., minor=1.),
                       rectangle(3.8, 3.8, 4.2, 4.2), rectangle(5., 3.5, 6., 4.5)):
            with self.subTest(center=tuple(second.center())), self.assertRaisesRegex(ValueError, 'strictly separated'):
                trim_polynomial_with_conics(source, (second, circle), 'remove')
        with self.assertRaisesRegex(ValueError, 'one profile to keep'):
            trim_polynomial_with_conics(source, (circle, rectangle(1., 1., 2., 2.)), 'keep')
        with self.assertRaisesRegex(ValueError, 'full circular or elliptical'):
            trim_polynomial_with_conics(source, (rectangle(1., 1., 2., 2.),), 'remove')

    def test_spatial_pose_and_face_orientation_do_not_change_clearance_or_area(self):
        source = SurfaceBody(boxed_surface(True))
        circle = profile(x=3., y=3., major=.7, minor=.7)
        polygonal = polygon(((5.2, 4.8), (5.7, 6.), (6.2, 4.9)))
        placement = cad.Location((-18., 11., 7.), (39., -24., 7.))
        placed = SurfaceBody(-source.face.moved(placement))
        moved = tuple(tool.moved(placement) for tool in (circle, polygonal))
        expected = trim_polynomial_with_conics(source, (circle, polygonal), 'remove')
        actual = trim_polynomial_with_conics(placed, moved, 'remove')
        self.assertEqual(actual.face.wrapped.Orientation(), placed.face.wrapped.Orientation())
        self.assertAlmostEqual(integrated_area(actual.face), integrated_area(expected.face), places=7)
