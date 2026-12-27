"""Torus rays isolate up to four crossings, then apply the exact native trim."""
from unittest import TestCase

import build123d as cad

from UI.model.sketch_toroidal_ray import forward_toroidal_point
from test_sketch_spherical_sector_point import FRAME,both_sides
from test_sketch_toroidal_point_projection import face_at,torus_point


class ToroidalRayTest(TestCase):
    def assert_world(self,actual,expected):
        self.assertLess((cad.Vector(actual)-cad.Vector(expected)).length,2.e-8)

    def test_first_crossing_on_placed_ring_and_inside_hole(self):
        face=face_at()
        for local,t,expected in (((-25.,0.,0.),12.,(-13.,0.,0.)),
                                 ((0.,0.,0.),7.,(7.,0.,0.)),
                                 ((9.,0.,0.),4.,(13.,0.,0.))):
            for support in both_sides(face):
                hit=forward_toroidal_point(FRAME.from_local_coords(local),FRAME.x_dir,support)
                self.assert_world(hit.point,FRAME.from_local_coords(expected))
                self.assertAlmostEqual(hit.distance,t,places=8)

    def test_sweep_then_tube_trim_can_discard_three_genuine_earlier_roots(self):
        origin=FRAME.from_local_coords((-25.,0.,0.))
        sweep=face_at(u=(310.,410.))
        hit=forward_toroidal_point(origin,FRAME.x_dir,sweep,expected='incomplete-sweep')
        self.assert_world(hit.point,FRAME.from_local_coords((7.,0.,0.)))
        self.assertAlmostEqual(hit.distance,32.,places=8)
        both=face_at(u=(310.,410.),v=(250.,360.))
        last=forward_toroidal_point(origin,FRAME.x_dir,both,expected='bounded-both')
        self.assert_world(last.point,FRAME.from_local_coords((13.,0.,0.)))
        self.assertAlmostEqual(last.distance,38.,places=8)
        self.assertEqual(last.role,'last-tube-rim')
        with self.assertRaisesRegex(ValueError,'original trim family'):
            forward_toroidal_point(origin,FRAME.x_dir,both,expected='full-ring')

    def test_native_normal_inside_dual_trim_and_grazing_contact_rejected(self):
        bounded=face_at(u=(20.,110.),v=(20.,120.))
        expected=torus_point(3.,65.,77.)
        source=torus_point(3.5,65.,77.)
        hit=forward_toroidal_point(source,expected-source,bounded)
        self.assert_world(hit.point,expected)
        self.assertAlmostEqual(hit.distance,.5,places=8)
        horizontal=face_at(frame=cad.Plane.XY)
        with self.assertRaisesRegex(ValueError,'grazing contacts'):
            forward_toroidal_point(cad.Vector(-5.,13.,0.),(1,0,0),horizontal)
        with self.assertRaisesRegex(ValueError,'misses the retained'):
            forward_toroidal_point(cad.Vector(0.,0.,-8.),(0,0,1),horizontal)
