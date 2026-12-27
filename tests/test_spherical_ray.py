"""Spherical Forward Vector uses actual entry/exit roots and finite native trims."""
from unittest import TestCase

import build123d as cad

from UI.model.sketch_spherical_ray import forward_spherical_point
from test_sketch_spherical_point_projection import geographic,wall
from test_sketch_spherical_sector_point import FRAME,both_sides,sector


class SphericalRayTest(TestCase):
    def assert_point(self,a,b):
        self.assertLess((cad.Vector(a)-cad.Vector(b)).length,2.e-8)

    def test_full_sphere_chooses_entry_from_outside_and_exit_from_inside(self):
        face=wall(cad.Solid.make_sphere(13.,FRAME))
        radial=(geographic(FRAME,1.,29.,12.)-FRAME.origin).normalized()
        for start,distance,sign in ((FRAME.origin+radial*24.,11.,1),(FRAME.origin+radial*2.,15.,-1)):
            for support in both_sides(face):
                result=forward_spherical_point(start,-radial,support)
                self.assert_point(result.point,FRAME.origin+radial*13.*sign)
                self.assertAlmostEqual(result.distance,distance,places=8)

    def test_periodic_band_uses_far_root_when_entry_is_outside_latitude_window(self):
        face=wall(cad.Solid.make_sphere(13.,FRAME,-60.,-25.))
        direction=(geographic(FRAME,1.,12.,45.)-FRAME.origin).normalized()
        start=FRAME.origin+direction*25.
        found=forward_spherical_point(start,-direction,face)
        self.assert_point(found.point,FRAME.origin-direction*13.)
        self.assertAlmostEqual(found.distance,38.,places=8)
        with self.assertRaisesRegex(ValueError,'misses the retained'):
            forward_spherical_point(FRAME.origin+FRAME.z_dir*30.,-FRAME.z_dir,face)

    def test_native_sector_retains_exit_or_exact_meridian_not_trim_snap(self):
        face=sector(width=90.)
        near=geographic(FRAME,25.,225.,0.)
        entry=(near-FRAME.origin).normalized()
        for support in both_sides(face):
            hit=forward_spherical_point(near,-entry,support,sector=True)
            self.assert_point(hit.point,geographic(FRAME,13.,45.,0.))
            self.assertAlmostEqual(hit.distance,38.,places=8)
        direction=(geographic(FRAME,1.,90.,20.)-FRAME.origin).normalized()
        boundary=forward_spherical_point(FRAME.origin+direction*20.,-direction,face,sector=True)
        self.assertEqual(boundary.role,'last-meridian')
        self.assert_point(boundary.point,geographic(FRAME,13.,90.,20.))
        direction=(geographic(FRAME,1.,91.,20.)-FRAME.origin).normalized()
        with self.assertRaisesRegex(ValueError,'misses the retained'):
            forward_spherical_point(FRAME.origin+direction*20.,-direction,face,sector=True)

    def test_tangent_backwards_and_origin_on_face_do_not_become_zero_length_hits(self):
        full=wall(cad.Solid.make_sphere(13.))
        with self.assertRaisesRegex(ValueError,'near-tangent'):
            forward_spherical_point(cad.Vector(-7,13,0),(1,0,0),full)
        with self.assertRaisesRegex(ValueError,'misses the retained'):
            forward_spherical_point(cad.Vector(13,0,0),(1,0,0),full)
        hit=forward_spherical_point(cad.Vector(13,0,0),(-1,0,0),full)
        self.assert_point(hit.point,cad.Vector(-13,0,0))
        self.assertAlmostEqual(hit.distance,26.)
