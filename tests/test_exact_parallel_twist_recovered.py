"""Actual rotated native sections and cap holes, not sampled loft parity."""
import math
import unittest

import build123d as cad

from UI.model.sweep_exact_parallel_twist import exact_parallel_twist
from test_planar_patch_surface import _brep


def holed_profile():
    exterior=cad.Wire.make_polygon([(-4.,-3.,0.),(5.,-3.,0.),(5.,3.,0.),(-4.,3.,0.)],close=True)
    inner=cad.Wire([cad.Edge.make_circle(.7,cad.Plane(origin=(2.,.65,0.)))])
    return cad.Face(exterior,[inner])


def rotation(height, total_height, degrees):
    count=math.ceil(abs(degrees)/60.)
    station=height/total_height*count
    band=min(count-1,int(station))
    step=math.radians(degrees)/count
    return (band+.5)*step+2.*math.atan((2.*(station-band)-1.)*math.tan(step/4.))


def turn(point, axis, theta):
    return point*math.cos(theta)+axis.cross(point)*math.sin(theta)


class ExactParallelTwistTest(unittest.TestCase):
    def assert_section(self, solid, axis, station, maxheight, angle):
        theta=rotation(station.dot(axis),maxheight,angle)
        hole=turn(cad.Vector(2.,.65,0.),axis,theta)+station
        material=turn(cad.Vector(-2.,1.,0.),axis,theta)+station
        seam=turn(cad.Vector(5.,1.,0.),axis,theta)+station
        self.assertFalse(solid.is_inside(hole))
        self.assertTrue(solid.is_inside(material))
        self.assertLess(min(cad.Vertex(*seam).distance_to(f) for f in solid.faces()), 2.e-7)

    def test_curved_monotone_spine_across_band_and_native_seams(self):
        profile=holed_profile()
        path=cad.Edge.make_bezier((0.,0.,0.),(2.,1.5,2.),(-1.,2.,6.),(3.,1.,10.))
        originals=_brep(profile),_brep(path)
        result=exact_parallel_twist(profile, (path,), 137.)
        self.assertTrue(result.is_valid)
        self.assertAlmostEqual(result.volume, profile.area*10.,delta=1.e-5)
        for t in (.1,.29,.45,.69,.83,.94):
            self.assert_section(result,cad.Vector(0,0,1),path.position_at(t),10.,137.)
        cap=[face for face in result.faces() if face.geom_type==cad.GeomType.PLANE]
        self.assertEqual(len(cap),2)
        self.assertTrue(all(len(face.inner_wires())==1 for face in cap))
        self.assertEqual((_brep(profile),_brep(path)),originals)

    def test_descending_workplane_and_explicit_negative_twist(self):
        profile=holed_profile()
        first=cad.Edge.make_line((0.,0.,0.),(-1.,2.,-3.))
        second=cad.Edge.make_line((-1.,2.,-3.),(2.,5.,-8.))
        result=exact_parallel_twist(profile,(first,second),-120.)
        self.assertAlmostEqual(result.volume,profile.area*8.,delta=1.e-5)
        for path in (first,second):
            self.assert_section(result,cad.Vector(0,0,-1),path.position_at(.44),8.,-120.)

    def test_rejects_reversing_normal_height_and_unsupported_angle(self):
        profile=holed_profile()
        bowed=cad.Edge.make_bezier((0.,0.,0.),(0.,2.,10.),(3.,1.,-10.),(2.,0.,6.))
        with self.assertRaisesRegex(ValueError,'strictly'):
            exact_parallel_twist(profile,(bowed,),65.)
        line=cad.Edge.make_line((0.,0.,0.),(0.,0.,8.))
        for angle in (0.,721.):
            with self.assertRaisesRegex(ValueError,'nonzero twist'):
                exact_parallel_twist(profile,(line,),angle)
