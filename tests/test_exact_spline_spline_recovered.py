"""Recognize complete registered native charts rather than sampled intersections."""
import math
import unittest

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BezierSurface
from OCP.TColgp import TColgp_Array2OfPnt

from UI.model.exact_spline_spline_section import exact_spline_spline_sections
from test_planar_patch_surface import _brep


def pair(kind='single', *, swap=False, shift=0.):
    def make(is_second):
        poles=TColgp_Array2OfPnt(1,3,1,3)
        for i in range(3):
            for j in range(3):
                u,v=i/2.,j/2.
                u2,v2=float(i==2),float(j==2)
                z=.25*u2+.2*v2+u*v
                if is_second:
                    rhs=v2-v+.1 if kind=='split' else v2-.8*v+.05 if kind=='asymmetric_split' else .3*(1.+.25*v) if kind=='straight' else .25+.15*v
                    extra=.2*u2 if kind=='quadratic' else 0.
                    z+=u*(1.+.25*v)-rhs+extra
                poles.SetValue(i+1,j+1,cad.Vector(8.*u+(shift if is_second else 0.),6.*v,z).to_pnt())
        native=Geom_BezierSurface(poles)
        if is_second and swap:
            native.ExchangeUV()
            native.VReverse()
        return cad.Face(BRepBuilderAPI_MakeFace(native,0.,1.,0.,1.,1.e-7).Face())
    return make(False),make(True)


def point(v,kind='single'):
    u=((v*v-v+.1) if kind=='split' else (.25+.15*v))/(1.+.25*v)
    return 8.*u,6.*v,.25*u*u+.2*v*v+u*v


class ExactSplineSplineTest(unittest.TestCase):
    def test_registered_swapped_reversed_native_charts_return_true_rational_section(self):
        for swap in (False,True):
            with self.subTest(swap=swap):
                a,b=pair(swap=swap)
                originals=_brep(a),_brep(b)
                edge,=exact_spline_spline_sections(a,b,(0.,0.,1.))
                self.assertIn(edge.geom_type,(cad.GeomType.BEZIER,cad.GeomType.BSPLINE))
                for v in (0.,.11,.34,.63,.94,1.):
                    p=cad.Vertex(*point(v))
                    self.assertLess(edge.distance_to(p),2.e-7)
                for t in (.11,.49,.73):
                    p=edge.position_at(t)
                    self.assertGreater(a.normal_at(p).cross(b.normal_at(p)).dot(edge.tangent_at(t)),1.e-6)
                self.assertEqual((_brep(a),_brep(b)),originals)

    def test_disconnected_native_branches_are_not_bridged_across_trim(self):
        a,b=pair('split')
        branches=exact_spline_spline_sections(a,b,(0.,0.,1.))
        self.assertEqual(len(branches),2)
        for v in (.04,.09,.91,.98):
            self.assertLess(min(edge.distance_to(cad.Vertex(*point(v,'split'))) for edge in branches),2.e-7)
        trim=(1.-math.sqrt(.6))*.5
        for v in (trim,1.-trim):
            self.assertLess(min(edge.distance_to(cad.Vertex(*point(v,'split'))) for edge in branches),2.e-7)
        self.assertTrue(all(edge.distance_to(cad.Vertex(0.,3.,.05))>1. for edge in branches))

    def test_unregistered_non_affine_and_opening_are_not_approximated(self):
        for kwargs,reason in (({'shift':14.},'overlapping rectangle'),({'kind':'quadratic'},'affine-different')):
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(ValueError,reason):
                exact_spline_spline_sections(*pair(**kwargs),(0.,0.,1.))
        a,_=pair()
        with self.assertRaisesRegex(ValueError,'distinct'):
            exact_spline_spline_sections(a,a,(0.,0.,1.))
