"""Finite spherical-skin projection against independent distances and stations."""
import math
from unittest import TestCase

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.TopoDS import TopoDS

from UI.model.sketch_spherical_point_projection import closest_spherical_point


def wall(solid):
    return next(face for face in solid.faces() if face.geom_type == cad.GeomType.SPHERE)


def geographic(frame, radius, longitude, latitude):
    u, v = map(math.radians, (longitude, latitude))
    return frame.from_local_coords((radius*math.cos(v)*math.cos(u), radius*math.cos(v)*math.sin(u),
                                    radius*math.sin(v)))


class SphericalPointProjectionTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual - expected).length, 2.e-8)

    def test_complete_native_sphere_has_one_radial_foot_inside_outside_and_at_poles(self):
        frame = cad.Plane(origin=(40., -15., 22.), x_dir=(1., 1., 0.), z_dir=(1., -1., 2.))
        face = wall(cad.Solid.make_sphere(7., frame))
        for radius, longitude, latitude in ((18., 146., 28.), (2., -151., -28.), (7., 35., 0.),
                                             (14., 0., 90.), (1., 0., -90.)):
            with self.subTest(radius=radius, longitude=longitude, latitude=latitude):
                source = geographic(frame, radius, longitude, latitude)
                result = closest_spherical_point(source, face)
                self.assertEqual(result.role, 'sphere-interior')
                self.assert_point(result.point, geographic(frame, 7., longitude, latitude))
                self.assertAlmostEqual((source-result.point).length, abs(radius-7.))
        with self.assertRaisesRegex(ValueError, 'sphere center'):
            closest_spherical_point(frame.origin, face)

    def test_band_keeps_longitude_through_seam_and_only_clamps_latitude(self):
        frame = cad.Plane(origin=(31., -13., 7.), x_dir=(1., -1., 0.), z_dir=(1., 1., -2.))
        low, high = -22., 37.
        face = wall(cad.Solid.make_sphere(13., frame, low, high))
        reversed_face = cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))
        for radius, longitude, latitude, end, role in (
                (18., -1., 20., 20., 'band-interior'),
                (3., 1., 75., high, 'last-latitude'),
                (19., 191., -67., low, 'first-latitude'),
                (7., 270., 0., 0., 'band-interior'),
                (13., 0., 20., 20., 'band-interior')):
            with self.subTest(longitude=longitude, latitude=latitude, radius=radius):
                source = geographic(frame, radius, longitude, latitude)
                expected = geographic(frame, 13., longitude, end)
                leg = math.radians(latitude-end)
                expected_dist = math.sqrt((radius-13.)**2 + 52.*radius*math.sin(leg/2.)**2)
                for side in (face, reversed_face):
                    result = closest_spherical_point(source, side)
                    self.assert_point(result.point, expected)
                    self.assertEqual(result.role, role)
                    self.assertAlmostEqual((source-result.point).length, expected_dist)
                native = BRepAdaptor_Surface(face.wrapped, True)
                for i in range(13):
                    u = native.FirstUParameter() + math.tau*i/12
                    for j in range(6):
                        v = math.radians(low+(high-low)*j/5)
                        independently_sampled = cad.Vector(native.Value(u, v).Coord())
                        self.assertGreaterEqual((source-independently_sampled).length + 1.e-10, expected_dist)

    def test_band_rejects_axis_circle_ties_even_off_center(self):
        frame = cad.Plane(origin=(-8., 2., 19.), x_dir=(0., 1., 0.), z_dir=(1., 0., 1.))
        band = wall(cad.Solid.make_sphere(11., frame, -20., 45.))
        for z in (-18., -3., 4., 17.):
            with self.subTest(z=z), self.assertRaisesRegex(ValueError, 'axis of this spherical band'):
                closest_spherical_point(frame.origin + frame.z_dir*z, band)
        with self.assertRaisesRegex(ValueError, 'sphere center'):
            closest_spherical_point(frame.origin, band)
        nearby = frame.from_local_coords((.001, 0., 18.))
        self.assert_point(closest_spherical_point(nearby, band).point, geographic(frame, 11., 0., 45.))

    def test_single_pole_caps_distinguish_unique_axis_pole_from_a_circle_of_minimizers(self):
        frame = cad.Plane(origin=(31., -13., 7.), x_dir=(1., -1., 0.), z_dir=(1., 1., -2.))
        for sign in (-1., 1.):
            lo, hi = (-90., -28.) if sign < 0. else (28., 90.)
            face = wall(cad.Solid.make_sphere(17., frame, lo, hi))
            reverse = cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))
            for skin in (face, reverse):
                for axial in (2., 23.):
                    pole = closest_spherical_point(frame.origin + frame.z_dir*sign*axial, skin)
                    self.assert_point(pole.point, frame.origin + frame.z_dir*sign*17.)
                    self.assertEqual(pole.role, 'north-pole' if sign > 0 else 'south-pole')
                with self.assertRaisesRegex(ValueError, 'axis of this spherical band or cap'):
                    closest_spherical_point(frame.origin - frame.z_dir*sign*10., skin)
                with self.assertRaisesRegex(ValueError, 'sphere center'):
                    closest_spherical_point(frame.origin, skin)
                for longitude, latitude, end, role in (
                    (173., sign*66., sign*66., 'cap-interior'),
                    (-1., -sign*22., sign*28., 'first-latitude' if sign > 0 else 'last-latitude'),
                    (1., sign*55., sign*55., 'cap-interior'),
                ):
                    source = geographic(frame, 23., longitude, latitude)
                    foot = closest_spherical_point(source, skin)
                    self.assertEqual(foot.role, role)
                    self.assert_point(foot.point, geographic(frame, 17., longitude, end))

    def test_refuses_open_wedge_and_holed_skin_not_just_nominal_sphere(self):
        frame = cad.Plane.XY
        full = cad.Solid.make_sphere(10., frame)
        bore = cad.Solid.make_cylinder(1.3, 26., cad.Plane(origin=(3., 2., -13.)))
        choices = (
            wall(cad.Solid.make_sphere(10., frame, -90., 90., 240.)),
            wall(cad.Solid.make_sphere(10., frame, -25., 90.).cut(bore)),
            wall(full.cut(bore)),
        )
        for choice in choices:
            with self.subTest(face=choice), self.assertRaisesRegex(ValueError, 'latitude|spherical face'):
                closest_spherical_point(cad.Vector(6., 1., 2.), choice)
        with self.assertRaisesRegex(ValueError, 'spherical face'):
            closest_spherical_point(cad.Vector(6., 1., 2.), cad.Face.make_rect(10., 10.))
        with self.assertRaisesRegex(ValueError, 'finite standalone'):
            closest_spherical_point(cad.Vector(float('inf'), 0., 0.), wall(full))
        with self.assertRaisesRegex(ValueError, 'certified spherical projection range'):
            closest_spherical_point(cad.Vector(101000., 0., 0.), wall(full))
