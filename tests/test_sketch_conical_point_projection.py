"""Distance witnesses for exact point feet on native trimmed conical surfaces."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.sketch_conical_point_projection import closest_conical_point
from test_piecewise_cone_closest import cone
from test_planar_patch_surface import _brep
from test_sketch_cylindrical_point_projection import polar


def expected_on_cone(u, v, angle):
    return polar(4. + v * math.sin(angle), u, v * math.cos(angle))


def offset_on_meridian(u, v, angle, signed):
    normal = polar(math.cos(angle), u, -math.sin(angle))
    return expected_on_cone(u, v, angle) + normal * signed


class ConicalPointProjectionTest(TestCase):
    def assert_foot(self, face, source, expected, role):
        original = _brep(face)
        actual = closest_conical_point(source, face)
        self.assertEqual(actual.role, role)
        self.assertLess((actual.point - expected).length, 2.e-7)
        self.assertAlmostEqual(face.distance_to(cad.Vertex(*source)), (source - actual.point).length,
                               delta=2.e-7)
        self.assertLess(face.distance_to(cad.Vertex(*actual.point)), 2.e-7)
        self.assertEqual(_brep(face), original)

    def test_full_frustum_uses_generator_distance_and_clamps_both_rims(self):
        for slope in (.36, -.23):
            face = cone(u=(0., math.tau), v=(1., 6.), semi=slope)
            for u, station, offset, expected_v, role in (
                    (-2.4, 3.2, 1.7, 3.2, 'inside-interior'),
                    (1.4, 4.1, -1.2, 4.1, 'inside-interior'),
                    (1.3, -2., 2., 1., 'inside-first-rim'),
                    (2.9, 8.3, 1.5, 6., 'inside-last-rim')):
                with self.subTest(slope=slope, role=role, offset=offset):
                    source = offset_on_meridian(u, station, slope, offset)
                    self.assert_foot(face, source, expected_on_cone(u, expected_v, slope), role)

    def test_sector_wrap_selects_each_generator_and_combined_rim_corners(self):
        u0, u1, slope = 5.5, 6.8, .25
        face = cone(u=(u0, u1), v=(0., 5.), semi=slope)
        for u, projected_u, free_v, expected_v, role in (
                (5.1, u0, 3., 3., 'start-interior'),
                (.83, u1, 2.2, 2.2, 'end-interior'),
                (.1, .1, 2., 2., 'inside-interior'),
                (5.15, u0, -2., 0., 'start-first-rim'),
                (.89, u1, 7., 5., 'end-last-rim')):
            radial = 7. * math.cos(u - projected_u)
            z = (free_v - (radial - 4.) * math.sin(slope)) / math.cos(slope)
            with self.subTest(role=role):
                self.assert_foot(face, polar(7., u, z), expected_on_cone(projected_u, expected_v, slope), role)

    def test_trimmed_face_is_rigid_invariant_and_orientation_independent(self):
        slope = -.31
        face = cone(u=(.35, 1.6), v=(0., 4.), semi=slope)
        pose = cad.Pos(13., -20., 45.) * cad.Rot(-33., 29., 69.)
        source = offset_on_meridian(1.3, 5.2, slope, 2.)
        expected = expected_on_cone(1.3, 4., slope)
        a = cad.Vertex(*source).moved(pose).center()
        b = cad.Vertex(*expected).moved(pose).center()
        for oriented in (face, cad.Face(face.wrapped.Reversed())):
            self.assert_foot(oriented.moved(pose), a, b, 'inside-last-rim')

    def test_gap_tie_is_not_resolved_by_edge_order_or_axial_shift(self):
        slope = .21
        face = cone(u=(0., math.pi / 2.), v=(0., 5.), semi=slope)
        bisector = 5. * math.pi / 4.
        for z in (-8., .5, 11.):
            with self.assertRaisesRegex(ValueError, 'ambiguous between'):
                closest_conical_point(polar(8., bisector, z), face)
        self.assert_foot(face, polar(8., bisector + .001, 11.), expected_on_cone(0., 5., slope), 'start-last-rim')
        self.assert_foot(face, polar(8., bisector - .001, 11.), expected_on_cone(math.pi / 2., 5., slope),
                         'end-last-rim')

    def test_forbidden_axis_apex_hole_and_nonfinite_cases_have_no_approximate_snap(self):
        ordinary = cone()
        with self.assertRaisesRegex(ValueError, 'cone axis'):
            closest_conical_point(cad.Vector(0., 0., 2.), ordinary)
        with self.assertRaisesRegex(ValueError, 'finite standalone'):
            closest_conical_point(cad.Vector(math.inf, 0., 2.), ordinary)
        with self.assertRaisesRegex(ValueError, 'certified conical'):
            closest_conical_point(cad.Vector(200_000., 0., 2.), ordinary)
        apex = next(face for face in cad.Solid.make_cone(4., 0., 8.).faces()
                    if face.geom_type == cad.GeomType.CONE)
        with self.assertRaisesRegex(ValueError, 'away from the apex'):
            closest_conical_point(cad.Vector(6., 6., 4.), apex)
        with self.assertRaisesRegex(ValueError, 'without holes'):
            closest_conical_point(cad.Vector(6., 6., 4.), cone(u=(0., math.tau), holes=((.8, 2.5, .15),)))
        with self.assertRaisesRegex(ValueError, 'without holes or caps'):
            closest_conical_point(cad.Vector(6., 6., 4.), cad.Face.make_rect(10., 10.))
