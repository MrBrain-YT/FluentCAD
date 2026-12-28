"""Test metric projection against exact native cylindrical windows."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.sketch_cylindrical_opening_point import closest_cylindrical_opening_point, cylindrical_opening_support
from test_round_guide_path_sweep import cylinder
from test_sketch_cylindrical_point_projection import polar
from test_spline_projection_openings import with_openings
from test_planar_patch_surface import _brep


class CylindricalOpeningPointTest(TestCase):
    def assert_projection(self, face, source, expected, role):
        result = closest_cylindrical_opening_point(source, face)
        self.assertEqual(result.role, role)
        self.assertLess((result.point - expected).length, 2.e-7)
        self.assertAlmostEqual((result.point - source).length, face.distance_to(cad.Vertex(*source)), delta=2.e-7)

    def test_all_four_inner_rims_are_exact_and_native_topology_is_unchanged(self):
        face = with_openings(cylinder(), ((.8, 1.8, 2., 8.),))
        before = _brep(face)
        for u, v, a, b, role in (
            (.82, 4., .8, 4., 'opening-start-middle'),
            (1.78, 4., 1.8, 4., 'opening-end-middle'),
            (1.3, 2.1, 1.3, 2., 'inside-opening-bottom'),
            (1.3, 7.9, 1.3, 8., 'inside-opening-top'),
        ):
            for radius in (3.3, 8.1):
                with self.subTest(role=role, radius=radius):
                    self.assert_projection(face, polar(radius, u, v), polar(5., a, b), role)
        self.assertEqual(_brep(face), before)

    def test_rim_choice_is_physical_chord_metric_not_uv_or_cylinder_arc_length(self):
        face = with_openings(cylinder(), ((.8, 2.4, 2., 8.),))
        # At angular offset 0.5 rad: UV distance .5, on-face arc 2.5,
        # but metric rim penalty is sqrt(4*r*R*sin(.25)**2).
        self.assert_projection(face, polar(2., 1.3, 3.65), polar(5., .8, 3.65), 'opening-start-middle')
        self.assert_projection(face, polar(7., 1.3, 3.65), polar(5., 1.3, 2.), 'inside-opening-bottom')
        face = with_openings(cylinder(), ((.3, 2.8, .1, 9.9),))
        # The chord at radius 5 for one radian is shorter than the arc
        # and shorter than this axial penalty.
        self.assert_projection(face, polar(5., 1.3, 5.), polar(5., .3, 5.), 'opening-start-middle')

    def test_material_and_outer_sector_and_caps_are_not_replaced_by_the_inner_rim(self):
        face = with_openings(cylinder((5.4, 6.9)), ((5.8, 6.7, 2., 8.),))
        cases = (
            (.05, 1., .05, 1., 'inside-middle'),
            (5.5, 5., 5.5, 5., 'inside-middle'),
            (5.1, 5., 5.4, 5., 'start-middle'),
            (7.1, 15., 6.9, 10., 'end-top'),
            (.05, -2., .05, 0., 'inside-bottom'),
            (.05, 2.03, .05, 2., 'inside-opening-bottom'),
        )
        for u, v, a, b, role in cases:
            with self.subTest(u=u, v=v):
                self.assert_projection(face, polar(8., u, v), polar(5., a, b), role)

    def test_near_ties_choose_correct_side_and_exact_ties_are_refused(self):
        face = with_openings(cylinder(), ((.8, 1.8, 1., 9.),))
        with self.assertRaisesRegex(ValueError, 'distinct cylindrical opening boundaries'):
            closest_cylindrical_opening_point(polar(6., 1.3, 5.), face)
        for epsilon, expected, role in ((-1.e-5, .8, 'opening-start-middle'), (1.e-5, 1.8, 'opening-end-middle')):
            self.assert_projection(face, polar(6., 1.3 + epsilon, 5.), polar(5., expected, 5.), role)
        face = with_openings(cylinder(), ((.8, 1.8, 4., 6.),))
        with self.assertRaisesRegex(ValueError, 'distinct cylindrical opening boundaries'):
            closest_cylindrical_opening_point(polar(5., 1.3, 5.), face)

    def test_rigid_pose_and_face_reversal_preserve_the_same_native_opening_rim(self):
        face = with_openings(cylinder((.25, 2.4)), ((.8, 1.8, 2., 8.),))
        pose = cad.Pos(40., -7., 25.) * cad.Rot(20., -43., 71.)
        source, expected = (cad.Vertex(*point).moved(pose).center()
                            for point in (polar(7., 1.25, 2.07), polar(5., 1.25, 2.)))
        for candidate in (face, cad.Face(face.wrapped.Reversed())):
            self.assert_projection(candidate.moved(pose), source, expected, 'inside-opening-bottom')

    def test_unsupported_topology_and_axis_are_rejected(self):
        for face in (
            cylinder(), cylinder(holes=((.8, 5., .3),)),
            with_openings(cylinder(), ((.8, 1.8, 2., 8.), (2.1, 2.4, 2., 4.))),
        ):
            with self.assertRaisesRegex(ValueError, 'one strictly internal native rectangular'):
                cylindrical_opening_support(face)
        face = with_openings(cylinder(), ((.8, 1.8, 2., 8.),))
        with self.assertRaisesRegex(ValueError, 'cylinder axis'):
            closest_cylindrical_opening_point(cad.Vector(0., 0., 5.), face)
