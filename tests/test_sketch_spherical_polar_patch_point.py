"""Nearest feet on a native spherical patch whose chart collapses at one pole."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.sketch_spherical_patch_point import closest_spherical_patch_point
from UI.model.sketch_spherical_point_projection import closest_spherical_point
from UI.model.sketch_spherical_polar_patch_point import (
    closest_spherical_polar_patch_point, spherical_polar_patch_point_domain,
)
from UI.model.sketch_spherical_sector_point import closest_spherical_sector_point
from test_sketch_spherical_patch_point import patch
from test_sketch_spherical_point_projection import geographic
from test_sketch_spherical_sector_point import FRAME, both_sides


class PolarSphericalPatchPointTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((actual-expect).length, 2.e-8)

    def test_axial_or_tied_azimuth_still_has_one_world_point_when_the_pole_wins(self):
        for sign in (-1., 1.):
            latitudes = (-90., 35.) if sign < 0 else (-35., 90.)
            expected = FRAME.origin + FRAME.z_dir*(sign*13.)
            for face in both_sides(patch(u=(0., 80.), v=latitudes)):
                for source in (FRAME.origin + FRAME.z_dir*(sign*7.),
                               geographic(FRAME, 12., 220., sign*25.),
                               geographic(FRAME, 12., 220., 0.)):
                    with self.subTest(sign=sign, source=tuple(source)):
                        foot = closest_spherical_polar_patch_point(source, face)
                        self.assertEqual(foot.role, 'north-pole' if sign > 0 else 'south-pole')
                        self.assert_point(foot.point, expected)

    def test_opposite_axis_and_shared_meridian_scores_at_nonpole_do_not_guess(self):
        for sign in (-1., 1.):
            latitudes = (-90., 35.) if sign < 0 else (-35., 90.)
            face = patch(u=(0., 80.), v=latitudes)
            for source in (FRAME.origin - FRAME.z_dir*(sign*6.),
                           geographic(FRAME, 12., 220., -sign*70.)):
                with self.subTest(sign=sign, source=tuple(source)), self.assertRaisesRegex(ValueError, 'along a latitude'):
                    closest_spherical_polar_patch_point(source, face)
        face = patch(u=(0., 240.), v=(-40., 90.))
        with self.assertRaisesRegex(ValueError, 'along a latitude'):
            closest_spherical_polar_patch_point(geographic(FRAME, 12., 300., 67.), face)
        with self.assertRaisesRegex(ValueError, 'sphere center'):
            closest_spherical_polar_patch_point(FRAME.origin, face)

    def test_native_wrapped_polar_patch_has_interior_projection_latitude_and_two_distinct_corners(self):
        for sign in (-1., 1.):
            latitudes = (-90., -22.) if sign < 0 else (22., 90.)
            latitude_role = 'last-latitude' if sign < 0 else 'first-latitude'
            for face in both_sides(patch(v=latitudes)):
                for lon, lat, target_u, target_v, role in (
                    (352., sign*45., 352., sign*45., 'polar-patch-interior'),
                    (12., -sign*42., 12., sign*22., latitude_role),
                    (295., -sign*48., 315., sign*22., 'first-meridian/'+latitude_role),
                    (75., -sign*48., 45., sign*22., 'last-meridian/'+latitude_role),
                ):
                    with self.subTest(sign=sign, longitude=lon, latitude=lat):
                        source = geographic(FRAME, 18., lon, lat)
                        result = closest_spherical_polar_patch_point(source, face)
                        expect = geographic(FRAME, 13., target_u, target_v)
                        self.assertEqual(result.role, role)
                        self.assert_point(result.point, expect)
                        distance = (source-expect).length
                        for cand_u in range(315, 406, 15):
                            for cand_v in range(22, 91, 8):
                                other = geographic(FRAME, 13., cand_u, sign*cand_v)
                                self.assertGreaterEqual((source-other).length + 1.e-10, distance)

    def test_distinct_pole_and_latitude_tie_is_refused_and_each_side_recovers(self):
        frame = cad.Plane.XY
        face = patch(u=(0., 80.), v=(-35., 90.), frame=frame)
        azimuth, v0 = map(math.radians, (200., -35.))
        along = math.cos(azimuth-math.radians(80.))
        tie_z = along*math.cos(v0)/(1.-math.sin(v0))
        source = cad.Vector(math.cos(azimuth), math.sin(azimuth), tie_z)*18.
        with self.assertRaisesRegex(ValueError, 'between the two latitudes'):
            closest_spherical_polar_patch_point(source, face)
        north = closest_spherical_polar_patch_point(source + cad.Vector(0., 0., .1), face)
        self.assertEqual(north.role, 'north-pole')
        self.assert_point(north.point, cad.Vector(0., 0., 13.))
        edge = closest_spherical_polar_patch_point(source - cad.Vector(0., 0., .1), face)
        self.assertEqual(edge.role, 'last-meridian/first-latitude')
        self.assert_point(edge.point, geographic(frame, 13., 80., -35.))

    def test_real_native_walls_and_reversed_faces_keep_their_own_meridian_station(self):
        frame = cad.Plane.XY
        shell = cad.Solid.make_sphere(13., frame, -20., 90., 140.)
        sphere, = [face for face in shell.faces() if face.geom_type == cad.GeomType.SPHERE]
        p = geographic(frame, 18., 155., 50.)
        normal = frame.z_dir.cross(geographic(frame, 1., 140., 0.))
        exact = (p-normal*p.dot(normal)).normalized()*13.
        for face in both_sides(sphere):
            foot = closest_spherical_polar_patch_point(p, face)
            self.assertEqual(foot.role, 'last-meridian')
            self.assert_point(foot.point, exact)

    def test_preexisting_domains_stay_separate_and_pierced_patch_is_rejected(self):
        face = patch(u=(0., 155.), v=(-20., 90.), frame=cad.Plane.XY)
        p = geographic(cad.Plane.XY, 18., 30., 50.)
        with self.assertRaisesRegex(ValueError, 'complete spherical face'):
            closest_spherical_point(p, face)
        with self.assertRaisesRegex(ValueError, 'two native meridians'):
            closest_spherical_sector_point(p, face)
        with self.assertRaisesRegex(ValueError, 'four open meridian'):
            closest_spherical_patch_point(p, face)
        hole = face.cut(cad.Box(1.7, 4., 1.8).translate((0., 12.5, 0.))).faces()[0]
        self.assertEqual(len(hole.inner_wires()), 1)
        for candidate in (hole, patch(v=(-20., 40.)), patch(v=(-90., 90.)), patch(u=(0., 360.), v=(20., 90.))):
            with self.subTest(face=candidate), self.assertRaisesRegex(ValueError, 'one pole'):
                spherical_polar_patch_point_domain(candidate)
        with self.assertRaisesRegex(ValueError, 'finite standalone'):
            closest_spherical_polar_patch_point(cad.Vector(0., 0., float('nan')), face)
        with self.assertRaisesRegex(ValueError, 'certified spherical projection range'):
            closest_spherical_polar_patch_point(cad.Vector(101000., 0., 0.), face)
