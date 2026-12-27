"""Exact finite point projections use metric normals, not radial ellipse scaling."""
import math
from unittest import TestCase

import build123d as cad
from OCP.TopoDS import TopoDS

from UI.model.sketch_planar_elliptic_point import (
    closest_planar_elliptic_point, directed_planar_elliptic_point,
)


FRAME = cad.Plane(origin=(31., -13., 7.), x_dir=(1., -1., 0.), z_dir=(1., 1., -2.))
ANGLE = math.radians(27.)
INNER = cad.Plane(FRAME.from_local_coords((-5., -1., 0.)),
                  x_dir=FRAME.x_dir*math.cos(ANGLE) + FRAME.y_dir*math.sin(ANGLE),
                  z_dir=FRAME.z_dir)
CIRCLE = cad.Plane(FRAME.from_local_coords((4., 3., 0.)), x_dir=FRAME.x_dir, z_dir=FRAME.z_dir)


def ellipse(hole_wires=()):
    return cad.Face(cad.Wire.make_ellipse(14., 8., FRAME), list(hole_wires))


def openings():
    return cad.Wire.make_ellipse(3., 1.7, INNER), cad.Wire.make_circle(1.2, CIRCLE)


def both_sides(face):
    return face, cad.Face(TopoDS.Face_s(face.wrapped.Reversed()))


def rim(plane, a, b, angle):
    u, v = math.cos(angle), math.sin(angle)
    return (plane.from_local_coords((a*u, b*v, 0.)),
            (plane.x_dir*(u/a) + plane.y_dir*(v/b)).normalized())


class PlanarEllipticPointTest(TestCase):
    def assert_point(self, actual, expected):
        self.assertLess((actual - expected).length, 2.e-8)

    def test_tilted_ellipse_orthogonal_interior_and_metric_outer_boundary(self):
        for face in both_sides(ellipse()):
            p = FRAME.from_local_coords((3., -2., 0.))
            interior = closest_planar_elliptic_point(p - FRAME.z_dir*4., face)
            self.assert_point(interior.point, p)
            self.assertEqual(interior.role, 'interior')
            for angle in (.4, 1.2, 2.7, 4.3, 5.7):
                with self.subTest(angle=angle, normal=tuple(face.normal_at())):
                    p, n = rim(FRAME, 14., 8., angle)
                    source = p + n*6. + FRAME.z_dir*9.
                    result = closest_planar_elliptic_point(source, face)
                    self.assert_point(result.point, p)
                    self.assertEqual(result.role, 'outer-rim')
                    self.assertAlmostEqual((source - result.point).length, math.hypot(6., 9.), places=8)

    def test_eccentric_rotated_holes_select_their_own_rim_not_the_outer_ellipse(self):
        for face in both_sides(ellipse(openings())):
            for plane, a, b, role in (
                    (INNER, 3., 1.7, 'inner-elliptical-rim'),
                    (CIRCLE, 1.2, 1.2, 'inner-circular-rim')):
                for angle in (.2, 1.6, 3.2, 4.1):
                    with self.subTest(angle=angle, role=role):
                        p, n = rim(plane, a, b, angle)
                        foot = closest_planar_elliptic_point(p - n*.25 - FRAME.z_dir*5., face)
                        self.assert_point(foot.point, p)
                        self.assertEqual(foot.role, role)
            gap = FRAME.from_local_coords((0., 0., 0.))
            self.assert_point(closest_planar_elliptic_point(gap + FRAME.z_dir*2., face).point, gap)

    def test_equal_inner_nearest_points_fail_but_the_unique_major_tip_survives(self):
        face = ellipse(openings())
        for x in (-1.6, 0., 1.6):
            with self.assertRaisesRegex(ValueError, 'medial axis'):
                closest_planar_elliptic_point(INNER.from_local_coords((x, 0., 4.)), face)
        with self.assertRaisesRegex(ValueError, 'center of a circular opening'):
            closest_planar_elliptic_point(CIRCLE.origin - FRAME.z_dir*3., face)
        for sign in (-1., 1.):
            source = INNER.from_local_coords((sign*2.7, 0., -5.))
            foot = closest_planar_elliptic_point(source, face)
            self.assert_point(foot.point, INNER.from_local_coords((sign*3., 0., 0.)))
            self.assertEqual(foot.role, 'inner-elliptical-rim')

    def test_forward_hit_is_on_the_actual_oblique_ray_including_each_boundary(self):
        unit = (FRAME.x_dir*.2 + FRAME.y_dir*.1 - FRAME.z_dir).normalized()
        for face in both_sides(ellipse(openings())):
            for target in (
                FRAME.origin,
                rim(FRAME, 14., 8., .5)[0],
                rim(INNER, 3., 1.7, 1.6)[0],
                rim(CIRCLE, 1.2, 1.2, 3.2)[0],
            ):
                source = target - unit*11.
                self.assert_point(directed_planar_elliptic_point(source, unit, face), target)
                self.assert_point(directed_planar_elliptic_point(target, unit, face), target)
            for target in (
                INNER.origin, CIRCLE.origin,
                FRAME.from_local_coords((13., 5., 0.)),
            ):
                with self.subTest(target=tuple(target)), self.assertRaisesRegex(ValueError, 'misses the material'):
                    directed_planar_elliptic_point(target - unit*11., unit, face)
        with self.assertRaisesRegex(ValueError, 'does not reach'):
            directed_planar_elliptic_point(FRAME.origin + unit, unit, face)
        with self.assertRaisesRegex(ValueError, 'parallel'):
            directed_planar_elliptic_point(FRAME.origin, FRAME.y_dir, face)

    def test_unsupported_boundary_and_excessive_local_distance_are_refused(self):
        for face in (cad.Face(cad.Wire.make_circle(4.)), cad.Face.make_rect(14., 8.)):
            with self.subTest(face=face), self.assertRaisesRegex(ValueError, 'native rim'):
                closest_planar_elliptic_point(FRAME.origin, face)
        face = ellipse()
        with self.assertRaisesRegex(ValueError, 'finite standalone'):
            closest_planar_elliptic_point(cad.Vector(0., float('nan'), 0.), face)
        with self.assertRaisesRegex(ValueError, 'elliptical projection range'):
            closest_planar_elliptic_point(FRAME.origin + FRAME.x_dir*100_005., face)
        with self.assertRaisesRegex(ValueError, 'finite point'):
            directed_planar_elliptic_point(cad.Vector(float('inf'), 0., 0.), -FRAME.z_dir, face)
        with self.assertRaisesRegex(ValueError, 'nonzero world'):
            directed_planar_elliptic_point(FRAME.origin, FRAME.z_dir*3., face)

    def test_domain_rejects_unreviewed_opening_count_and_unsupported_inner_shape(self):
        many = tuple(cad.Wire.make_circle(.6, cad.Plane(
            FRAME.from_local_coords((float(x), 0., 0.)), x_dir=FRAME.x_dir, z_dir=FRAME.z_dir))
                     for x in (-8, -4, 0, 4, 8))
        face = ellipse(many)
        self.assertTrue(face.is_valid)
        with self.assertRaisesRegex(ValueError, 'reviewed number'):
            closest_planar_elliptic_point(FRAME.origin, face)
        corners = [FRAME.from_local_coords((u, v, 0.))
                   for u, v in ((-2., -2.), (2., -2.), (2., 2.), (-2., 2.))]
        face = ellipse((cad.Wire.make_polygon(corners),))
        self.assertTrue(face.is_valid)
        with self.assertRaisesRegex(ValueError, 'one complete native conic'):
            closest_planar_elliptic_point(FRAME.origin, face)
