"""Exact forward ray through a verified native cylindrical window."""
import math
from unittest import TestCase

import build123d as cad
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.gp import gp_Dir, gp_Lin

from UI.model.sketch_cylindrical_ray import forward_cylindrical_opening_point, forward_cylindrical_point
from test_planar_patch_surface import _brep
from test_round_guide_path_sweep import cylinder
from test_sketch_cylindrical_point_projection import polar
from test_spline_projection_openings import with_openings


def midpoint_ray(u, v, start_radius=9.):
    start = polar(start_radius, u, v)
    direction = -polar(1., u, 0.)
    return start, direction


def native_distances(face, source, direction):
    oracle = IntCurvesFace_ShapeIntersector()
    oracle.Load(face.wrapped, 1.e-9)
    oracle.Perform(gp_Lin(source.to_pnt(), gp_Dir(*direction)), 1.e-9, 1.e4)
    if not oracle.IsDone():
        raise AssertionError('The OCCT face intersection oracle did not finish.')
    return sorted(oracle.WParameter(i) for i in range(1, oracle.NbPnt() + 1))


class CylindricalOpeningRayTest(TestCase):
    def assert_hit(self, face, source, direction, expected, role, *, sector=None):
        foot = forward_cylindrical_opening_point(source, direction, face, sector=sector)
        self.assertEqual(foot.role, role)
        self.assertLess((foot.point - expected).length, 2.e-7)
        self.assertAlmostEqual(foot.distance, (source - expected).length, delta=2.e-7)
        self.assertLess((source + direction.normalized() * foot.distance - expected).length, 2.e-7)
        self.assertAlmostEqual(foot.distance, native_distances(face, source, direction)[0], delta=2.e-7)

    def test_first_root_inside_opening_yields_second_real_root(self):
        face = with_openings(cylinder(), ((.8, 1.8, 2., 8.),))
        original = _brep(face)
        source, direction = midpoint_ray(1.3, 5.)
        self.assert_hit(face, source, direction, polar(5., 1.3 + math.pi, 5.), 'interior-middle', sector=False)
        self.assert_hit(face, *midpoint_ray(2.1, 5.), polar(5., 2.1, 5.), 'interior-middle')
        self.assert_hit(face, *midpoint_ray(1.3, 5., start_radius=3.), polar(5., 1.3 + math.pi, 5.), 'interior-middle')
        self.assertEqual(_brep(face), original)

    def test_inner_rails_rims_and_corners_keep_the_entry_root(self):
        face = with_openings(cylinder(), ((.8, 1.8, 2., 8.),))
        for u, v, role in (
            (.8, 5., 'opening-start-middle'), (1.8, 5., 'opening-end-middle'),
            (1.3, 2., 'interior-opening-bottom'), (1.3, 8., 'interior-opening-top'),
            (.8, 2., 'opening-start-opening-bottom'), (1.8, 8., 'opening-end-opening-top'),
            (.8 - 1.e-6, 5., 'interior-middle'),
        ):
            with self.subTest(u=u, v=v):
                self.assert_hit(face, *midpoint_ray(u, v), polar(5., u, v), role)
        for u, v in ((.8 + 1.e-6, 5.), (1.3, 8. - 1.e-6)):
            self.assert_hit(face, *midpoint_ray(u, v), polar(5., u + math.pi, v), 'interior-middle')

    def test_both_roots_in_same_opening_do_not_snap_to_nearest_rim(self):
        face = with_openings(cylinder(), ((.4, 4.6, 2., 8.),))
        self.assertEqual(native_distances(face, *midpoint_ray(1., 5.)), [])
        with self.assertRaisesRegex(ValueError, 'misses the retained'):
            forward_cylindrical_opening_point(*midpoint_ray(1., 5.), face)
        plain = with_openings(cylinder(), ((.8, 1.8, 2., 8.),))
        with self.assertRaisesRegex(ValueError, 'misses the retained'):
            forward_cylindrical_opening_point(polar(1., 1.3, 5.), polar(1., 1.3, 0.), plain)

    def test_later_root_can_miss_axial_or_sector_trim_independently(self):
        face = with_openings(cylinder(), ((.8, 1.8, 2., 8.),))
        source, horizontal = midpoint_ray(1.3, 2.)
        angled = horizontal + cad.Vector(0., 0., 1.)
        with self.assertRaisesRegex(ValueError, 'misses the retained'):
            forward_cylindrical_opening_point(source, angled, face)
        face = with_openings(cylinder((5.4, 6.9)), ((5.8, 6.7, 2., 8.),))
        with self.assertRaisesRegex(ValueError, 'misses the retained'):
            forward_cylindrical_opening_point(*midpoint_ray(.05, 5.), face, sector=True)
        self.assert_hit(face, *midpoint_ray(.05, 2.), polar(5., .05, 2.), 'interior-opening-bottom', sector=True)

    def test_placed_wrapped_sector_exit_and_reverse_orientation(self):
        face = with_openings(cylinder((3.05, 6.85)), ((3.13, 3.42, 2., 8.),))
        pose = cad.Pos(40., -7., 25.) * cad.Rot(20., -43., 71.)
        source, direction = midpoint_ray(3.25, 5.)
        target = polar(5., 3.25 + math.pi, 5.)
        def placed(point):
            return cad.Vertex(*point).moved(pose).center()
        for candidate in (face, cad.Face(face.wrapped.Reversed())):
            self.assert_hit(candidate.moved(pose), placed(source), placed(source + direction) - placed(source),
                            placed(target), 'interior-middle', sector=True)

    def test_separate_mode_rejects_wrong_trim_and_keeps_legacy_behavior(self):
        face = with_openings(cylinder(), ((.8, 1.8, 2., 8.),))
        operands = midpoint_ray(1.3, 5.)
        with self.assertRaisesRegex(ValueError, 'without holes'):
            forward_cylindrical_point(*operands, face)
        with self.assertRaisesRegex(ValueError, 'reviewed periodic or sector'):
            forward_cylindrical_opening_point(*operands, face, sector=True)
        with self.assertRaisesRegex(ValueError, 'strictly internal'):
            forward_cylindrical_opening_point(*operands, cylinder())
        with self.assertRaisesRegex(ValueError, 'parallel to the cylinder axis'):
            forward_cylindrical_opening_point(operands[0], (0., 0., 8.), face)
