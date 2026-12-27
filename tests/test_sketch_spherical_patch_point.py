"""Metric point feet on a native spherical rectangle with four real boundaries."""
import math
from unittest import TestCase

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt, gp_Sphere

from UI.model.sketch_spherical_patch_point import closest_spherical_patch_point, spherical_patch_point_domain
from UI.model.sketch_spherical_point_projection import closest_spherical_point
from UI.model.sketch_spherical_sector_point import closest_spherical_sector_point
from test_sketch_spherical_point_projection import geographic
from test_sketch_spherical_sector_point import FRAME, both_sides


def patch(u=(315., 405.), v=(-20., 38.), frame=FRAME, radius=13.):
    sphere = gp_Sphere(gp_Ax3(gp_Pnt(*frame.origin), gp_Dir(*frame.z_dir), gp_Dir(*frame.x_dir)), radius)
    bounds = tuple(map(math.radians, (*u, *v)))
    return cad.Face(BRepBuilderAPI_MakeFace(sphere, *bounds).Face())


class SphericalPatchPointTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((actual - expect).length, 2.e-8)

    def test_native_interval_crossing_zero_has_interior_and_independent_latitude_feet(self):
        for face in both_sides(patch()):
            for u, v, target_v, radius, role in (
                    (332., 18., 18., 10., 'patch-interior'), (18., -6., -6., 18., 'patch-interior'),
                    (6., -62., -20., 6., 'first-latitude'), (350., 76., 38., 20., 'last-latitude')):
                with self.subTest(u=u, v=v):
                    source = geographic(FRAME, radius, u, v)
                    foot = closest_spherical_patch_point(source, face)
                    self.assertEqual(foot.role, role)
                    self.assert_point(foot.point, geographic(FRAME, 13., u, target_v))

    def test_nearest_meridian_station_is_orthogonal_on_the_3d_great_circle(self):
        face = patch(u=(25., 145.), v=(-40., 50.))
        for longitude, latitude, end, role in (
                (4., 25., 25., 'first-meridian'), (186., -22., 145., 'last-meridian')):
            source = geographic(FRAME, 18., longitude, latitude)
            source_direction = source - FRAME.origin
            meridian_direction = geographic(FRAME, 1., end, 0.)-FRAME.origin
            great_circle_normal = FRAME.z_dir.cross(meridian_direction).normalized()
            expect = (source_direction - great_circle_normal*source_direction.dot(great_circle_normal)).normalized()
            foot = closest_spherical_patch_point(source, face)
            self.assertEqual(foot.role, role)
            self.assert_point(foot.point, FRAME.origin + expect*13.)
            self.assertGreater((foot.point-geographic(FRAME, 13., end, latitude)).length, .2)

    def test_true_corners_include_behind_patch_case_where_clamping_atan2_is_wrong(self):
        frame = cad.Plane.XY
        face = patch(u=(0., 80.), v=(-10., 50.), frame=frame)
        for u, v, end_u, end_v, role in (
                (100., 77., 80., 50., 'last-meridian/last-latitude'),
                (-32., -62., 0., -10., 'first-meridian/first-latitude'),
                (200., -1., 80., 50., 'last-meridian/last-latitude')):
            with self.subTest(u=u, v=v):
                source = geographic(frame, 18., u, v)
                foot = closest_spherical_patch_point(source, face)
                self.assertEqual(foot.role, role)
                expect = geographic(frame, 13., end_u, end_v)
                self.assert_point(foot.point, expect)
                distance = (source - expect).length
                for candidate_u in range(0, 81, 10):
                    for candidate_v in range(-10, 51, 10):
                        other = geographic(frame, 13., candidate_u, candidate_v)
                        self.assertGreaterEqual((source - other).length + 1.e-10, distance)

    def test_distinct_azimuth_latitude_and_axis_minimizers_are_not_collapsed_to_one(self):
        with self.assertRaisesRegex(ValueError, 'between the two meridians'):
            closest_spherical_patch_point(geographic(FRAME, 18., 300., 20.), patch(u=(0., 240.)))
        with self.assertRaisesRegex(ValueError, 'between the two latitudes'):
            closest_spherical_patch_point(geographic(FRAME, 18., 200., 0.), patch(u=(0., 80.), v=(-35., 35.)))
        with self.assertRaisesRegex(ValueError, 'along a meridian'):
            closest_spherical_patch_point(geographic(FRAME, 18., 180., 0.), patch(u=(0., 90.), v=(-30., 35.)))
        with self.assertRaisesRegex(ValueError, 'along a latitude'):
            closest_spherical_patch_point(FRAME.origin - FRAME.z_dir*4., patch())
        with self.assertRaisesRegex(ValueError, 'sphere center'):
            closest_spherical_patch_point(FRAME.origin, patch())
        # Moving just to either side of the excluded-range bisector must
        # recover a unique point on the correct original boundary.
        for u, role in ((299.9, 'last-meridian'), (300.1, 'first-meridian')):
            side = closest_spherical_patch_point(geographic(FRAME, 18., u, 20.), patch(u=(0., 240.)))
            self.assertEqual(side.role, role)

    def test_pierced_and_nonrectangular_supports_never_pass_a_bbox_only_check(self):
        original = patch(u=(0., 155.), v=(-40., 45.), frame=cad.Plane.XY)
        cutter = cad.Box(1.7, 4., 1.8).translate((0., 12.5, 0.))
        pierced = original.cut(cutter).faces()
        self.assertEqual(len(pierced), 1)
        self.assertEqual(len(pierced[0].inner_wires()), 1)
        for face in (pierced[0], patch(v=(-90., 38.)), patch(u=(0., 360.)), cad.Face.make_rect(10., 10.)):
            with self.subTest(face=face), self.assertRaisesRegex(ValueError, 'four open meridian'):
                spherical_patch_point_domain(face)
        with self.assertRaisesRegex(ValueError, 'nonpolar boundaries'):
            spherical_patch_point_domain(patch(v=(-89.7, 37.)))
        with self.assertRaisesRegex(ValueError, 'finite standalone'):
            closest_spherical_patch_point(cad.Vector(0., 0., float('inf')), patch())
        with self.assertRaisesRegex(ValueError, 'certified spherical projection range'):
            closest_spherical_patch_point(cad.Vector(101000., 0., 0.), patch())

    def test_no_implicit_update_to_older_full_wrap_or_two_meridian_calculations(self):
        face = patch()
        source = geographic(FRAME, 18., 0., 0.)
        with self.assertRaisesRegex(ValueError, 'complete spherical face'):
            closest_spherical_point(source, face)
        with self.assertRaisesRegex(ValueError, 'two native meridians'):
            closest_spherical_sector_point(source, face)
        self.assert_point(closest_spherical_patch_point(source, face).point, geographic(FRAME, 13., 0., 0.))
