"""Certified offset of oblique native spline trims, without changing their UV region."""

import unittest

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BezierSurface
from OCP.GeomConvert import GeomConvert
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.gp import gp_Pnt, gp_Vec

from UI.model.polygonal_spline_offset import certified_polygonal_offset,polygonal_spline_offset
from UI.model.polynomial_surface_chart import finite_polynomial_chart
from UI.model.polynomial_surface_restriction import build_polynomial_polygon
from UI.model.restore_polygonal_spline_domain import native_trim_polygon
from UI.model.triangular_patch import triangular_spatial_patch
from test_restore_holed_polygonal_domain import holed_polygon
from test_restore_polygonal_spline_domain import bilinear_support,trim_uv_polygon
from test_round_face_modifications import _brep
from test_triangular_spatial_patch import outline


POLYGON=((.12,.16),(.87,.22),(.78,.77),(.27,.88))


def polynomial_face(*,bspline=False):
    controls=TColgp_Array2OfPnt(1,4,1,4)
    for i in range(4):
        for j in range(4):
            u,v=i/3.,j/3.
            height=.45*u*v+(.7 if i==2 and j==1 else 0.)
            controls.SetValue(i+1,j+1,gp_Pnt(9.*u,8.*v,height))
    support=Geom_BezierSurface(controls)
    if bspline:
        support=GeomConvert.SurfaceToBSplineSurface_s(support)
        support.InsertUKnot(.34,1,1.e-9,False)
        support.InsertVKnot(.57,1,1.e-9,False)
    full=cad.Face(BRepBuilderAPI_MakeFace(support,0.,1.,0.,1.,1.e-7).Face())
    return build_polynomial_polygon(finite_polynomial_chart(full),POLYGON)


class PolygonalSplineOffsetTest(unittest.TestCase):
    def assert_normal_displacement(self,first,result,distance,samples):
        source,target=(BRep_Tool.Surface_s(face.wrapped) for face in (first,result))
        sign=-1. if first.wrapped.Orientation().name.endswith('REVERSED') else 1.
        for u,v in samples:
            p,du,dv=gp_Pnt(),gp_Vec(),gp_Vec()
            source.D1(u,v,p,du,dv)
            n=np.cross(du.Coord(),dv.Coord())
            expected=np.asarray(p.Coord())+sign*distance*n/np.linalg.norm(n)
            measured=np.asarray(target.Value(u,v).Coord())
            np.testing.assert_allclose(measured,expected,atol=1.e-7,rtol=0.)

    def test_triangle_true_offset_both_signs_and_zero_copy(self):
        source=triangular_spatial_patch(list(outline().edges())).face
        before=_brep(source)
        for distance in (.1,-.15,0.):
            result=polygonal_spline_offset(source,distance)
            self.assertTrue(result.is_valid)
            self.assertEqual(len(result.edges()),3)
            self.assertFalse(result.is_same(source))
            self.assertEqual(result.geom_type,cad.GeomType.OFFSET if distance else cad.GeomType.BEZIER)
            self.assert_normal_displacement(source,result,distance,((.2,.15),(.4,.3),(.04,.9),(.5,.5)))
        self.assertEqual(_brep(source),before)

    def test_oblique_bspline_knots_and_rotated_reversed_face_keep_exact_uv_chords(self):
        for bspline in (False,True):
            with self.subTest(bspline=bspline):
                face=-polynomial_face(bspline=bspline).moved(cad.Location((17.,-8.,5.),(23.,-17.,51.)))
                chart=finite_polynomial_chart(face)
                result=polygonal_spline_offset(face,.12)
                self.assertTrue(result.is_valid)
                self.assertEqual(result.wrapped.Orientation(),face.wrapped.Orientation())
                points=native_trim_polygon(result,chart)
                self.assertEqual(len(points),4)
                for expected in POLYGON:
                    self.assertEqual(sum(np.linalg.norm(point-expected)<1.e-7 for point in points),1)
                self.assert_normal_displacement(face,result,.12,((.2,.25),(.4,.5),(.78,.4)))

    def test_out_of_certificate_holed_or_folded_faces_fail_closed(self):
        face=polynomial_face()
        limit=certified_polygonal_offset(face).max_distance
        with self.assertRaisesRegex(ValueError,'certified regular distance'):
            polygonal_spline_offset(face,limit*1.05)
        with self.assertRaisesRegex(ValueError,'without holes'):
            polygonal_spline_offset(holed_polygon(),.1)
        folded=trim_uv_polygon(bilinear_support(fold=True),((.1,.03),(.8,.06),(.78,.22),(.13,.25)))
        with self.assertRaisesRegex(ValueError,'fold-free|degenerate'):
            polygonal_spline_offset(folded,.1)
