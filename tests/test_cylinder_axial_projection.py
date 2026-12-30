"""Exact pointwise closest path crossing physical axial rims of a cylinder."""
from math import isclose, pi
from unittest import TestCase

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.sketch_cylinder_closest import (
    closest_projection_across_cylinder_rims, closest_projection_of_oblique_segment,
)
from test_round_guide_path_sweep import cylinder


def face(angle=360.):
    return next(f for f in cad.Solid.make_cylinder(5., 8., angle=angle).faces()
                if f.geom_type == cad.GeomType.CYLINDER)


def line(a=(9., 2., -2.), b=(3., 9., 11.)):
    return cad.Edge.make_line(a, b)


class CylinderAxialProjectionTest(TestCase):
    def assert_oracle(self, parts, source, support, pose=cad.Location()):
        corner = None
        for part in parts:
            edge = part.edge
            low, high = part.interval
            self.assertTrue(edge.is_valid)
            if part.role == 'side':
                self.assertEqual(edge.geom_type, cad.GeomType.BEZIER)
                self.assertTrue(BRepAdaptor_Curve(edge.wrapped).Bezier().IsRational())
            else:
                self.assertEqual(edge.geom_type, cad.GeomType.CIRCLE)
                self.assertAlmostEqual(BRepAdaptor_Curve(edge.wrapped).Circle().Radius(), 5.)
            for inner in (0., .14, .29, .43, .56, .71, .86, 1.):
                t = low + (high - low) * inner
                p = source.position_at(t)
                world = cad.Vertex(*p).moved(pose)
                radial = cad.Vector(p.X, p.Y, 0.).normalized() * 5.
                projected = cad.Vertex(radial.X, radial.Y, min(8., max(0., p.Z))).moved(pose)
                self.assertLess(edge.distance_to(projected), 2.e-6)
                self.assertAlmostEqual((world.center() - projected.center()).length,
                                       support.distance_to(world), delta=2.e-6)
                if inner in (0., 1.):
                    self.assertLess((edge.position_at(inner) - projected.center()).length, 2.e-7)
            if corner is not None:
                self.assertLess((edge.position_at(0.) - corner).length, 2.e-7)
            corner = edge.position_at(1.)

    def test_both_rims_have_exact_stations_and_native_piece_types(self):
        source, support = line(), face()
        with self.assertRaisesRegex(ValueError, 'crosses an axial rim'):
            closest_projection_of_oblique_segment(source, support)
        result = closest_projection_across_cylinder_rims(source, support)
        self.assertEqual([part.role for part in result], ['lower-rim', 'side', 'upper-rim'])
        bounds = [0., 2./13., 10./13., 1.]
        for piece, (low, high) in zip(result, zip(bounds[:-1], bounds[1:]), strict=True):
            self.assertTrue(isclose(piece.interval[0], low))
            self.assertTrue(isclose(piece.interval[1], high))
        self.assert_oracle(result, source, support)

    def test_regular_sector_and_reverse_tilt_keep_directed_roles(self):
        support = face(125.)
        source = line().reversed()
        pose = cad.Pos(24., -12., 3.) * cad.Rot(-21., 34., 76.)
        transformed = support.moved(pose)
        result = closest_projection_across_cylinder_rims(source.moved(pose), transformed)
        self.assertEqual([part.role for part in result], ['upper-rim', 'side', 'lower-rim'])
        self.assert_oracle(result, source, transformed, pose=pose)

    def test_only_one_crossed_rim_yields_only_two_pieces(self):
        for source, expected in ((line((9., 2., 2.), (3., 9., 11.)), ['side', 'upper-rim']),
                                 (line((9., 2., -2.), (3., 9., 4.)), ['lower-rim', 'side'])):
            with self.subTest(expected=expected):
                support = face()
                result = closest_projection_across_cylinder_rims(source, support)
                self.assertEqual([part.role for part in result], expected)
                self.assert_oracle(result, source, support)

    def test_incomplete_or_ambiguous_faces_are_never_treated_as_axial_only(self):
        cases = (
            (line((8., 2., 1.), (3., 9., 6.)), face(), 'does not cross'),
            (line((9., 0., -2.), (-3., 0., 11.)), face(), 'ambiguous'),
            (line((9., 0., -2.), (8., 0., 11.)), face(), 'projects to a point'),
            (line((9., 2., -1.e-9), (3., 9., 7.)), face(), 'too close'),
            (line((9., 2., -2.), (3., 9., 11.)), face(35.), 'leaves the angular sector'),
        )
        for source, support, error in cases:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                closest_projection_across_cylinder_rims(source, support)

    def test_perforated_side_must_not_implicitly_fill_a_hole(self):
        holed = cylinder((0., pi / 2.), (0., 8.), holes=((.8, 4., .3),))
        with self.assertRaisesRegex(ValueError, 'opening|hole'):
            closest_projection_across_cylinder_rims(line(), holed)
