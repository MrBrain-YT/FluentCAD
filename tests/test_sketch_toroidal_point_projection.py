"""Point-to-torus projection on real periodic and trimmed ring BREP faces."""
import math
from unittest import TestCase

import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt, gp_Torus

from UI.model.sketch_toroidal_point_projection import closest_toroidal_point, toroidal_point_domain
from test_sketch_spherical_sector_point import FRAME, both_sides
from test_zz_toroidal_surface_tools import side, torus

R, r = 10., 3.


def face_at(u=(0., 360.), v=(0., 360.), frame=FRAME, major=R, minor=r):
    axes = gp_Ax3(gp_Pnt(*frame.origin), gp_Dir(*frame.z_dir), gp_Dir(*frame.x_dir))
    native = gp_Torus(axes, major, minor)
    return cad.Face(BRepBuilderAPI_MakeFace(native, *map(math.radians, (*u, *v))).Face())


def torus_point(tube_radius, u, v, frame=FRAME):
    u, v = map(math.radians, (u, v))
    rho = R+tube_radius*math.cos(v)
    return frame.from_local_coords((rho*math.cos(u), rho*math.sin(u), tube_radius*math.sin(v)))


class ToroidalPointProjectionTest(TestCase):
    def assert_point(self, actual, expect):
        self.assertLess((actual-expect).length, 2.e-8)

    def test_complete_native_torus_picks_exact_tube_point_inside_outside_and_at_both_seams(self):
        for face in both_sides(face_at()):
            for u, v, tube in ((0., 0., 5.), (20., -65., .5), (175., 215., 4.),
                               (-1., 345., 2.5), (239., 0., 3.), (0., 115., 1.5)):
                with self.subTest(u=u, v=v):
                    source = torus_point(tube, u, v)
                    foot = closest_toroidal_point(source, face)
                    self.assertEqual(foot.role, 'torus-interior')
                    self.assert_point(foot.point, torus_point(r, u, v))
                    self.assertAlmostEqual((source-foot.point).length, abs(tube-r), places=8)

    def test_constrained_azimuth_projects_to_real_meridian_plane_before_choosing_minor_angle(self):
        face = face_at(u=(20., 110.))
        for u, v, edge, role in (
                (155., 30., 110., 'last-azimuth'), (-27., 45., 20., 'first-azimuth')):
            source = torus_point(5., u, v)
            along = torus_point(0., edge, 0.)-FRAME.origin
            azimuth = along.normalized()
            core = FRAME.origin + along
            tangent = FRAME.z_dir.cross(azimuth)
            meridian_vector = source-core
            direction = (meridian_vector-tangent*meridian_vector.dot(tangent)).normalized()
            expect = core + direction*r
            result = closest_toroidal_point(source, face)
            self.assertEqual(result.role, role)
            self.assert_point(result.point, expect)
            self.assertGreater((expect-torus_point(r, edge, v)).length, .25)

    def test_partial_minor_span_uses_native_rims_and_does_not_make_full_azimuth_a_seam_boundary(self):
        for face in both_sides(face_at(v=(40., 110.))):
            for u, v, expected_v, role in (
                    (-1., 65., 65., 'torus-interior'), (0., 150., 110., 'last-tube-rim'),
                    (1., -3., 40., 'first-tube-rim'), (325., 40., 40., 'first-tube-rim')):
                source = torus_point(4., u, v)
                point = closest_toroidal_point(source, face)
                self.assertEqual(point.role, role)
                self.assert_point(point.point, torus_point(r, u, expected_v))

    def test_wrapped_rectangular_trim_has_two_exact_corners_and_separate_interiors(self):
        for face in both_sides(face_at(u=(315., 405.), v=(280., 400.))):
            for u, v, best_u, best_v, role in (
                    (350., 5., 350., 5., 'torus-interior'),
                    (12., -15., 12., -15., 'torus-interior'),
                    (60., 70., 45., 40., 'last-azimuth/last-tube-rim'),
                    (285., 210., 315., 280., 'first-azimuth/first-tube-rim')):
                with self.subTest(u=u, v=v):
                    expect = torus_point(r, best_u, best_v)
                    source = torus_point(5., u, v)
                    foot = closest_toroidal_point(source, face)
                    self.assertEqual(foot.role, role)
                    self.assert_point(foot.point, expect)
                    for candidate_u in range(315, 406, 10):
                        for candidate_v in range(280, 401, 15):
                            other = torus_point(r, candidate_u, candidate_v)
                            self.assertGreaterEqual((source-other).length+1.e-10, (source-expect).length)

    def test_axis_core_and_both_distinct_trim_ties_fail_then_perturbed_source_recovers(self):
        full = face_at()
        for z in (-17., 0., 12.):
            with self.assertRaisesRegex(ValueError, 'rotation axis'):
                closest_toroidal_point(FRAME.origin + FRAME.z_dir*z, full)
        with self.assertRaisesRegex(ValueError, 'meridian center'):
            closest_toroidal_point(torus_point(0., 32., 0.), full)
        clamped_core = FRAME.from_local_coords((-10., math.sqrt(300.), 0.))
        with self.assertRaisesRegex(ValueError, 'meridian center'):
            closest_toroidal_point(clamped_core, face_at(u=(0., 60.)))
        angular = face_at(u=(0., 240.))
        with self.assertRaisesRegex(ValueError, 'two toroidal azimuth boundaries'):
            closest_toroidal_point(torus_point(5., 300., 30.), angular)
        for u, role in ((299.9, 'last-azimuth'), (300.1, 'first-azimuth')):
            self.assertEqual(closest_toroidal_point(torus_point(5., u, 30.), angular).role, role)
        minor = face_at(v=(0., 120.))
        with self.assertRaisesRegex(ValueError, 'two toroidal minor boundaries'):
            closest_toroidal_point(torus_point(5., 50., 240.), minor)
        for v, role in ((239.9, 'last-tube-rim'), (240.1, 'first-tube-rim')):
            self.assertEqual(closest_toroidal_point(torus_point(5., 50., v), minor).role, role)

    def test_nominal_torus_without_native_trim_proof_and_out_of_range_sources_are_refused(self):
        full = face_at(frame=cad.Plane.XY)
        drilled = full.cut(cad.Box(1.5, 1.5, 1.5).translate(torus_point(r, 60., 45., cad.Plane.XY))).faces()
        self.assertEqual(len(drilled), 1)
        self.assertEqual(len(drilled[0].inner_wires()), 1)
        for face in (drilled[0], cad.Face.make_rect(10., 10.)):
            with self.subTest(face=face), self.assertRaisesRegex(ValueError, 'regular ring torus'):
                toroidal_point_domain(face)
        with self.assertRaisesRegex(ValueError, 'finite standalone'):
            closest_toroidal_point(cad.Vector(0., 0., float('nan')), full)
        with self.assertRaisesRegex(ValueError, 'certified toroidal projection range'):
            closest_toroidal_point(cad.Vector(101000., 0., 0.), full)
        wall = side(torus(major=R, minor=r, start=-45., end=75., sweep=130.))
        source = torus_point(5., 60., 26., cad.Plane.XY)
        self.assert_point(closest_toroidal_point(source, wall).point, torus_point(r, 60., 26., cad.Plane.XY))
