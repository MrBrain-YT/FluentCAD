"""Finite nearest points on a pole-to-pole sector, not on the supporting sphere."""
import math
from unittest import TestCase

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt, gp_Sphere

from UI.model.sketch_spherical_point_projection import closest_spherical_point
from UI.model.sketch_spherical_sector_point import closest_spherical_sector_point, spherical_sector_point_domain
from test_sketch_spherical_point_projection import geographic, wall

FRAME = cad.Plane(origin=(31., -13., 7.), x_dir=(1., -1., 0.), z_dir=(1., 1., -2.))


def sector(frame=FRAME, width=240., radius=13.):
    return wall(cad.Solid.make_sphere(radius, frame, -90., 90., width))


def both_sides(face):
    return face, cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))


class SphericalSectorPointTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((actual - expect).length, 2.e-8)

    def test_interior_accepts_radial_foot_on_tilted_and_reversed_native_sector(self):
        for face in both_sides(sector()):
            for radius, longitude, latitude in ((18., 45., 20.), (3., 181., -60.), (13., 238., 75.)):
                with self.subTest(radius=radius, longitude=longitude, latitude=latitude):
                    p = geographic(FRAME, radius, longitude, latitude)
                    foot = closest_spherical_sector_point(p, face)
                    self.assertEqual(foot.role, 'sector-interior')
                    self.assert_point(foot.point, geographic(FRAME, 13., longitude, latitude))
                    self.assertAlmostEqual((p - foot.point).length, abs(radius - 13.))

    def test_meridian_uses_station_on_great_circle_not_same_source_latitude(self):
        for face in both_sides(sector()):
            for u, v, boundary, role in (
                    (255., 37., 240., 'last-meridian'),
                    (278., -23., 240., 'last-meridian'),
                    (322., 47., 0., 'first-meridian'),
                    (335., -56., 0., 'first-meridian')):
                with self.subTest(longitude=u, latitude=v):
                    source = geographic(FRAME, 18., u, v)
                    ray = source - FRAME.origin
                    meridian_normal = FRAME.z_dir.cross(geographic(FRAME, 1., boundary, 0.)-FRAME.origin).normalized()
                    great_circle_direction = (ray-meridian_normal*ray.dot(meridian_normal)).normalized()
                    expect = FRAME.origin + great_circle_direction*13.
                    result = closest_spherical_sector_point(source, face)
                    self.assertEqual(result.role, role)
                    self.assert_point(result.point, expect)
                    self.assertGreater((expect-geographic(FRAME, 13., boundary, v)).length, .15)
                    distance = (source-expect).length
                    # Additional independent lower-bound checks over the actual
                    # spherical chart, not only the two boundary curves.
                    for candidate_u in range(0, 241, 15):
                        for candidate_v in range(-90, 91, 10):
                            other = geographic(FRAME, 13., candidate_u, candidate_v)
                            self.assertGreaterEqual((source-other).length + 1.e-10, distance)

    def test_lifted_native_longitude_interval_crossing_zero_keeps_both_rims(self):
        support = gp_Sphere(gp_Ax3(gp_Pnt(*FRAME.origin), gp_Dir(*FRAME.z_dir), gp_Dir(*FRAME.x_dir)), 13.)
        low, high = map(math.radians, (315., 390.))
        face = cad.Face(BRepBuilderAPI_MakeFace(support, low, high, -math.pi/2., math.pi/2.).Face())
        for skin in both_sides(face):
            for source, expected, role in (
                    (352., 352., 'sector-interior'), (12., 12., 'sector-interior'),
                    (300., 315., 'first-meridian'), (44., 30., 'last-meridian')):
                point = closest_spherical_sector_point(geographic(FRAME, 6., source, 0.), skin)
                self.assertEqual(point.role, role)
                self.assert_point(point.point, geographic(FRAME, 13., expected, 0.))

    def test_poles_are_one_point_at_all_longitudes_and_backside_can_select_one(self):
        for face in both_sides(sector(width=80.)):
            for sign in (-1., 1.):
                role = 'north-pole' if sign > 0 else 'south-pole'
                expected = FRAME.origin + FRAME.z_dir*(sign*13.)
                for source in (FRAME.origin + FRAME.z_dir*(sign*8.),
                               geographic(FRAME, 11., 220., sign*25.)):
                    foot = closest_spherical_sector_point(source, face)
                    self.assertEqual(foot.role, role)
                    self.assert_point(foot.point, expected)

    def test_excluded_wedge_ties_distinct_meridians_poles_and_entire_boundary(self):
        for width, longitude, latitude in ((240., 300., 20.), (80., 220., 0.), (90., 180., 0.)):
            with self.subTest(width=width, longitude=longitude), self.assertRaisesRegex(ValueError, 'ambiguous on'):
                closest_spherical_sector_point(geographic(FRAME, 18., longitude, latitude), sector(width=width))
        for u, role in ((299.9, 'last-meridian'), (300.1, 'first-meridian')):
            point = closest_spherical_sector_point(geographic(FRAME, 18., u, 20.), sector())
            self.assertEqual(point.role, role)
        with self.assertRaisesRegex(ValueError, 'sphere center'):
            closest_spherical_sector_point(FRAME.origin, sector())

    def test_sector_route_refuses_full_wrap_additional_trims_or_unbounded_input(self):
        partial = cad.Solid.make_sphere(13., FRAME, -25., 90., 150.)
        broad = cad.Solid.make_sphere(13., cad.Plane.XY, -90., 90., 240.)
        hole = cad.Solid.make_cylinder(1.2, 35., cad.Plane((3., 2., -17.5)))
        for face in (wall(partial), wall(broad.cut(hole)),
                     wall(cad.Solid.make_sphere(13., FRAME)), cad.Face.make_rect(10., 10.)):
            with self.subTest(face=face), self.assertRaisesRegex(ValueError, 'two native meridians'):
                spherical_sector_point_domain(face)
        with self.assertRaisesRegex(ValueError, 'finite standalone'):
            closest_spherical_sector_point(cad.Vector(0., float('nan'), 0.), sector())
        with self.assertRaisesRegex(ValueError, 'certified spherical projection range'):
            closest_spherical_sector_point(cad.Vector(101000., 0., 0.), sector())
        # The older periodic recipe does not silently change its admitted
        # target family when this standalone sector calculation is added.
        with self.assertRaisesRegex(ValueError, 'complete spherical face'):
            closest_spherical_point(geographic(FRAME, 16., 40., 10.), sector())
