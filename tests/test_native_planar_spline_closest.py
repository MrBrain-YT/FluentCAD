"""Closest points on exact rational spline boundaries and periodic openings."""
from unittest import TestCase

import build123d as cad

from UI.model.sketch_planar_native_closest import (
    closest_native_planar_point, native_planar_closest_region, parse_native_planar_closest_region,
)
from test_native_planar_rational_trim import mixed_face


def rational_trim():
    top=cad.Edge.make_bezier((-5.,2.,0.),(-2.,6.,0.),(1.,4.,0.),(5.,2.,0.),
                             weights=(1.,.7,1.3,1.))
    opening=cad.Edge.make_spline([(-.9,0.,0.),(0.,.8,0.),(.85,.08,0.),(0.,-.9,0.)],periodic=True)
    return mixed_face(top,openings=(cad.Wire([opening]),)),top,opening


def station_offset(edge,station,distance,towards):
    point=edge.position_at(station)
    tangent=edge.tangent_at(station)
    normal=cad.Vector(-tangent.Y,tangent.X,0.).normalized()
    if normal.dot(towards-point)<0.:
        normal=-normal
    return point+normal*distance,point


class NativePlanarSplineClosestTest(TestCase):
    def test_weighted_outer_and_periodic_hole_find_known_native_stations_on_moved_face(self):
        base,top,opening=rational_trim()
        record=native_planar_closest_region(base)
        self.assertIn(['BEZIER',False],record['outer'])
        self.assertEqual(record['openings'],[[['BSPLINE',True]]])
        signature=parse_native_planar_closest_region(record)
        rigid=cad.Pos(18.,-23.,12.)*cad.Rot(11.,-35.,22.)
        chart=cad.Plane(rigid)
        moved=base.moved(rigid)
        for edge,t,offset,target in ((top,.37,.45,cad.Vector(0.,10.,0.)),
                                     (opening,.41,.13,cad.Vector(0.,0.,0.)),
                                     (opening,.88,.13,cad.Vector(0.,0.,0.))):
            with self.subTest(station=t):
                source,expected=station_offset(edge,t,offset,target)
                actual=closest_native_planar_point(chart.from_local_coords(source+cad.Vector(0.,0.,4.)),
                                                   moved,expected=signature)
                self.assertLess((actual-chart.from_local_coords(expected)).length,2.e-7)
                self.assertLess(moved.distance_to(cad.Vertex(*actual)),2.e-7)
        inside=cad.Vector(3.,1.,0.)
        actual=closest_native_planar_point(chart.from_local_coords(inside+cad.Vector(0.,0.,9.)),
                                           moved,expected=signature)
        self.assertLess((actual-chart.from_local_coords(inside)).length,2.e-8)

    def test_spline_circle_with_continuously_equal_nearest_points_refuses(self):
        from OCP.Geom import Geom_Circle
        from OCP.GeomConvert import GeomConvert
        from UI.model.curve_spans import make_curve_edge, native_curve

        # A true circle converted by the kernel to a positive-weight spline
        # can present a continuous family of closest stations at the center.
        base,top,_=rational_trim()
        curve,_,_=native_curve(cad.Edge.make_circle(.7))
        self.assertIsInstance(curve,Geom_Circle)
        rational=GeomConvert.CurveToBSplineCurve_s(curve)
        spline=make_curve_edge(rational)
        face=mixed_face(top,openings=(cad.Wire([spline]),))
        self.assertEqual(spline.geom_type,cad.GeomType.BSPLINE)
        with self.assertRaises(ValueError):
            closest_native_planar_point(cad.Vector(0.,0.,3.),face)

    def test_invalid_or_different_native_trim_recipe_refuses(self):
        base,top,_=rational_trim()
        record=native_planar_closest_region(base)
        signature=parse_native_planar_closest_region(record)
        changed=mixed_face(top,openings=(cad.Wire.make_circle(.8),))
        with self.assertRaisesRegex(ValueError,'changed.*trim topology'):
            closest_native_planar_point(cad.Vector(3.,0.,4.),changed,expected=signature)
        over=cad.Edge.make_bezier(*(cad.Vector(-5.+i,2.+.3*i*(10-i)/25.,0.) for i in range(11)))
        with self.assertRaisesRegex(ValueError,'degree, pole or weight limits'):
            closest_native_planar_point(cad.Vector(0.,5.,4.),mixed_face(over))
