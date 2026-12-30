"""Tolerance-controlled nearest path lifts across a native periodic chart."""
import math
from unittest import TestCase

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.curve_spans import curve_interval
from UI.model.sketch_generic_trimmed_closest import (
    approximate_generic_trimmed_curve,_whole_path_inside,_verify_periodic_common_coverage,
)


def cylindrical_wall(body):
    result,=(face for face in body.faces() if face.geom_type==cad.GeomType.CYLINDER)
    return result


def line():
    return cad.Edge.make_line((6.,-2.,2.),(6.,2.,4.))


def cylinder_foot(point):
    scale=4./math.hypot(point.X,point.Y)
    return cad.Vector(scale*point.X,scale*point.Y,point.Z)


def torus_foot(point):
    r=math.hypot(point.X,point.Y)
    q=math.hypot(r-6.,point.Z)
    radial=6.+2.*(r-6.)/q
    return cad.Vector(point.X*radial/r,point.Y*radial/r,2.*point.Z/q)


class GenericPeriodicClosestCurveTest(TestCase):
    def assert_path(self,source,face,oracle):
        path=approximate_generic_trimmed_curve(source,face,tolerance=.001,allow_periodic=True)
        self.assertEqual(path.edge.geom_type,cad.GeomType.BSPLINE)
        self.assertLessEqual(path.max_reviewed_error,.001)
        self.assertGreaterEqual(path.reviewed_stations,33)
        reverse=approximate_generic_trimmed_curve(source.reversed(),face,tolerance=.001,allow_periodic=True)
        first,last=(BRepAdaptor_Curve(item.edge.wrapped) for item in (path,reverse))
        for t in (0.,.043,.171,.282,.493,.5,.711,.846,.937,1.):
            expected=oracle(source.position_at(t))
            actual=cad.Vector(first.Value(t).Coord())
            back=cad.Vector(last.Value(1.-t).Coord())
            self.assertLess((actual-expected).length,.001)
            self.assertLess((actual-back).length,3.e-6)
            self.assertLess(face.distance_to(cad.Vertex(*actual)),3.e-6)
        return path

    def test_cylinder_real_periodic_seam_keeps_one_directed_reference(self):
        wall=cylindrical_wall(cad.Solid.make_cylinder(4.,6.))
        with self.assertRaises(ValueError):
            approximate_generic_trimmed_curve(line(),wall)
        path=self.assert_path(line(),wall,cylinder_foot)
        point=cad.Vector(BRepAdaptor_Curve(path.edge.wrapped).Value(.5).Coord())
        self.assertLess((point-cad.Vector(4.,0.,3.)).length,1.e-6)
        self.assertGreater(path.edge.length,3.)

    def test_doubly_periodic_torus_crosses_both_chart_seams_at_once(self):
        wall,=(face for face in cad.Solid.make_torus(6.,2.).faces() if face.geom_type==cad.GeomType.TORUS)
        source=cad.Edge.make_line((9.,-1.2,-.8),(9.,1.2,.8))
        path=self.assert_path(source,wall,torus_foot)
        middle=cad.Vector(BRepAdaptor_Curve(path.edge.wrapped).Value(.5).Coord())
        self.assertLess((middle-cad.Vector(8.,0.,0.)).length,1.e-6)

    def test_sphere_longitude_and_finite_angular_sector(self):
        sphere,=(face for face in cad.Solid.make_sphere(4.).faces() if face.geom_type==cad.GeomType.SPHERE)
        source=cad.Edge.make_line((6.,-2.,-.3),(6.,2.,.7))
        self.assert_path(source,sphere,lambda p:p.normalized()*4.)
        sector=cylindrical_wall(cad.Solid.make_cylinder(4.,6.,angle=100.).moved(cad.Rot(0.,0.,-50.)))
        self.assert_path(line(),sector,cylinder_foot)

    def test_thin_real_hole_is_not_treated_as_an_artificial_chart_seam(self):
        body=cad.Solid.make_cylinder(4.,6.)
        source=line()
        path=approximate_generic_trimmed_curve(source,cylindrical_wall(body),allow_periodic=True)
        cutter=cad.Solid.make_box(2.,.008,.4,cad.Plane(origin=(2.8,.123,2.8)))
        opened=cylindrical_wall(body.cut(cutter))
        self.assertEqual(len(opened.inner_wires()),1)
        with self.assertRaisesRegex(ValueError,'leaves or splits'):
            _whole_path_inside(path.edge,opened,allow_seam_split=True)
        with self.assertRaises(ValueError):
            approximate_generic_trimmed_curve(source,opened,allow_periodic=True)

    def test_native_common_coverage_rejects_gaps_and_overlaps_even_with_same_total_length(self):
        wall=cylindrical_wall(cad.Solid.make_cylinder(4.,6.))
        edge=approximate_generic_trimmed_curve(line(),wall,allow_periodic=True).edge
        a,b=curve_interval(edge,0.,.5),curve_interval(edge,.5,1.)
        _verify_periodic_common_coverage(edge,(b,a),(*a.vertices(),*b.vertices()))
        for pieces in ((curve_interval(edge,0.,.49),curve_interval(edge,.51,1.)),
                       (curve_interval(edge,0.,.55),curve_interval(edge,.45,1.))):
            with self.assertRaisesRegex(ValueError,'leaves or splits'):
                _verify_periodic_common_coverage(edge,pieces,tuple(v for piece in pieces for v in piece.vertices()))
