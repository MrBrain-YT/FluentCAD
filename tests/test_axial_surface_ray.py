"""Exact axial-side roots retain both finite angular and line/slant trim windows."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.sketch_conical_ray import forward_conical_point
from UI.model.sketch_cylindrical_ray import forward_cylindrical_point


def wall(body,kind):
    found,=(face for face in body.faces() if face.geom_type==kind)
    return found


class AxialSurfaceRayTest(TestCase):
    def assert_world(self,actual,expect):
        self.assertLess((cad.Vector(actual)-cad.Vector(expect)).length,2.e-8)

    def test_placed_cylinder_far_root_survives_angular_trim_while_entry_does_not(self):
        frame=cad.Plane(origin=(30.,-14.,6.),x_dir=(1.,1.,0.),z_dir=(1.,-1.,2.))
        support=wall(cad.Solid.make_cylinder(7.,9.,frame,angle=90.),cad.GeomType.CYLINDER)
        x=math.sqrt(49.-9.)
        expected=frame.from_local_coords((x,3.,4.))
        start=frame.from_local_coords((-15.,3.,4.))
        for side in (support,-support):
            foot=forward_cylindrical_point(start,frame.x_dir,side)
            self.assert_world(foot.point,expected)
            self.assertAlmostEqual(foot.distance,15.+x,places=8)
            self.assertEqual(foot.role,'interior-middle')
        cap_level=frame.from_local_coords((-15.,3.,10.))
        with self.assertRaisesRegex(ValueError,'misses the retained'):
            forward_cylindrical_point(cap_level,frame.x_dir,support)

    def test_cylinder_exact_corner_and_failure_modes_do_not_project_to_a_cap(self):
        sector=wall(cad.Solid.make_cylinder(5.,8.,angle=90.),cad.GeomType.CYLINDER)
        foot=forward_cylindrical_point(cad.Vector(11.,0.,8.),(-1,0,0),sector)
        self.assert_world(foot.point,(5.,0.,8.))
        self.assertEqual(foot.role,'start-side-top')
        with self.assertRaisesRegex(ValueError,'parallel to the cylinder axis'):
            forward_cylindrical_point(cad.Vector(5.,0.,-.5),(0,0,1),sector)
        with self.assertRaisesRegex(ValueError,'near-tangent cylinder'):
            forward_cylindrical_point(cad.Vector(-4.,5.,4.),(1,0,0),sector)
        with self.assertRaisesRegex(ValueError,'misses the retained'):
            forward_cylindrical_point(cad.Vector(-12.,-2.,4.),(1,0,0),sector)

    def test_placed_frustum_uses_axial_height_and_true_generator_window_independently(self):
        frame=cad.Plane(origin=(14.,-20.,7.),x_dir=(.5,1.,0.),z_dir=(1.,-.5,2.))
        side=wall(cad.Solid.make_cone(8.,3.,10.,frame,angle=90.),cad.GeomType.CONE)
        for z in (1.,5.,8.):
            radius=8.-.5*z
            root=math.sqrt(radius**2-1.7**2)
            start=frame.from_local_coords((-12.,1.7,z))
            for oriented in (side,-side):
                result=forward_conical_point(start,frame.x_dir,oriented)
                self.assert_world(result.point,frame.from_local_coords((root,1.7,z)))
                self.assertAlmostEqual(result.distance,12.+root,places=8)
        with self.assertRaisesRegex(ValueError,'misses the retained'):
            forward_conical_point(frame.from_local_coords((-12.,1.7,11.)),frame.x_dir,side)

    def test_frustum_corner_and_generator_ambiguity(self):
        face=wall(cad.Solid.make_cone(6.,3.,8.,angle=90.),cad.GeomType.CONE)
        corner=forward_conical_point(cad.Vector(10.,0.,8.),(-1,0,0),face)
        self.assert_world(corner.point,(3.,0.,8.))
        self.assertEqual(corner.role,'start-side-last-rim')
        with self.assertRaisesRegex(ValueError,'conical generator'):
            forward_conical_point(cad.Vector(6.,0.,0.),(-3.,0.,8.),face)
        with self.assertRaisesRegex(ValueError,'near-tangent cone'):
            forward_conical_point(cad.Vector(-6.,4.5,4.),(1,0,0),face)
