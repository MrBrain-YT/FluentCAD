"""Exact finite cylindrical point witnesses, native trim and true ambiguity."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.sketch_cylindrical_point_projection import closest_cylindrical_point
from test_planar_patch_surface import _brep
from test_round_guide_path_sweep import cylinder


def polar(r, angle, z):
    return cad.Vector(r * math.cos(angle), r * math.sin(angle), z)


class CylindricalPointProjectionTest(TestCase):
    def assert_foot(self, face, source, expected, role):
        original = _brep(face)
        foot = closest_cylindrical_point(source, face)
        self.assertEqual(foot.role, role)
        self.assertLess((foot.point - expected).length, 2.e-7)
        self.assertAlmostEqual((source - foot.point).length,
                               face.distance_to(cad.Vertex(*source)), delta=2.e-7)
        self.assertLess(face.distance_to(cad.Vertex(*foot.point)), 2.e-7)
        self.assertEqual(_brep(face), original)

    def test_band_preserves_angle_from_inside_and_outside_and_clamps_both_rims(self):
        face = cylinder(v=(1., 5.))
        for r, angle, z, projected_z, role in (
                (3., -2.2, 2., 2., 'inside-middle'),
                (7., 2.9, -4., 1., 'inside-bottom'),
                (8., -.2, 7., 5., 'inside-top')):
            with self.subTest(role=role):
                self.assert_foot(face, polar(r, angle, z), polar(5., angle, projected_z), role)

    def test_sector_wrap_distinguishes_each_side_and_corner_from_material_interior(self):
        # The trim crosses the periodic origin in world XY.
        face = cylinder((5.5, 6.8), (-3., 2.))
        for angle, z, want_angle, want_z, role in (
                (5.10, 0., 5.5, 0., 'start-middle'),
                (.85, 0., 6.8, 0., 'end-middle'),
                (.12, 0., .12, 0., 'inside-middle'),
                (5.10, -5., 5.5, -3., 'start-bottom'),
                (.85, 4., 6.8, 2., 'end-top'),
                (6.2, 4., 6.2, 2., 'inside-top')):
            with self.subTest(role=role):
                self.assert_foot(face, polar(8.5, angle, z), polar(5., want_angle, want_z), role)

    def test_rigid_world_and_reversed_native_orientation_give_same_point(self):
        face = cylinder((.4, 1.7), (0., 4.))
        pose = cad.Pos(40., -7., 25.) * cad.Rot(20., -43., 71.)
        source = cad.Vertex(*polar(7., 2.2, 8.)).moved(pose).center()
        expected = cad.Vertex(*polar(5., 1.7, 4.)).moved(pose).center()
        reversed_face = cad.Face(face.wrapped.Reversed())
        for oriented in (face, reversed_face):
            self.assert_foot(oriented.moved(pose), source, expected, 'end-top')

    def test_gap_bisector_refuses_tie_and_neighbouring_picks_change_side(self):
        face = cylinder((0., math.pi / 2.), (0., 5.))
        bisector = 5. * math.pi / 4.
        with self.assertRaisesRegex(ValueError, 'ambiguous between'):
            closest_cylindrical_point(polar(8., bisector, 9.), face)
        self.assert_foot(face, polar(8., bisector + .001, 9.), polar(5., 0., 5.), 'start-top')
        self.assert_foot(face, polar(8., bisector - .001, 9.), polar(5., math.pi / 2., 5.), 'end-top')

    def test_axis_nonfinite_and_nonrectangular_trims_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'cylinder axis'):
            closest_cylindrical_point(cad.Vector(0., 0., 3.), cylinder())
        with self.assertRaisesRegex(ValueError, 'finite standalone'):
            closest_cylindrical_point(cad.Vector(math.inf, 0., 2.), cylinder())
        with self.assertRaisesRegex(ValueError, 'certified cylindrical'):
            closest_cylindrical_point(cad.Vector(200_000., 0., 2.), cylinder())
        with self.assertRaisesRegex(ValueError, 'without holes'):
            closest_cylindrical_point(polar(7., .8, 4.), cylinder(holes=((.8, 5., .3),)))
        with self.assertRaisesRegex(ValueError, 'without holes or caps'):
            closest_cylindrical_point(polar(7., .8, 4.), cad.Face.make_rect(10., 10.))
