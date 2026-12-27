"""Reject competing nearest points on mixed trimmed planar supports."""
from unittest import TestCase

import build123d as cad

from UI.model.sketch_planar_native_closest import closest_native_planar_point, native_planar_closest_region
from test_planar_native_ray import capsule


class NativePlanarClosestTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual-cad.Vector(expected)).length, 3.e-8)

    def test_independent_witnesses_for_curved_end_straight_flank_and_inner_rim(self):
        base = capsule((1., 0.))
        move = cad.Pos(-21., 6., 11.) * cad.Rot(14., 31., -18.)
        frame = cad.Plane(move)
        actual = base.moved(move)
        cases = (
            ((6.9, 0., 9.), (6., 0., 0.)),
            ((-3.4, 0., 9.), (-3.4, 0., 0.)),
            ((1., 4.3, 9.), (1., 3., 0.)),
            ((1.35, 0., 9.), (1.75, 0., 0.)),
            ((-.1, 0., -.3), (-.1, 0., 0.)),
            ((3., 3.8, 8.), (3., 3., 0.)),
        )
        for position, target in cases:
            with self.subTest(position=position):
                point = closest_native_planar_point(frame.from_local_coords(position), actual)
                self.assert_point(point, frame.from_local_coords(target))

    def test_exact_center_of_circular_and_elliptical_holes_remains_ambiguous(self):
        outside = capsule().outer_wire()
        ellipse = cad.Wire.make_ellipse(1.8, .7)
        face = cad.Face(outside, (ellipse,))
        for shape, center in ((capsule((1., 0.)), (1., 0., 3.)), (face, (0., 0., 3.))):
            with self.subTest(center=center), self.assertRaisesRegex(ValueError, 'more than one nearest point'):
                closest_native_planar_point(cad.Vector(center), shape)
        self.assert_point(closest_native_planar_point(cad.Vector(0., .32, 5.), face), (0., .7, 0.))

    def test_rounded_cap_and_hole_topology_locked_to_original_kind(self):
        outer = capsule((1., 0.))
        record = native_planar_closest_region(outer)
        self.assertEqual(record['openings'], [[['CIRCLE', True]]])
        with self.assertRaisesRegex(ValueError, 'changed.*trim topology'):
            closest_native_planar_point(cad.Vector(3., 1., 2.), capsule(), expected=((('CIRCLE', True),), ()))
        with self.assertRaisesRegex(ValueError, 'bounded by lines'):
            native_planar_closest_region(cad.Face.make_rect(2., 2.))
