"""Exact affine sketch projection and bounded polygonal trim of native spline faces."""

import unittest

import build123d as cad
from OCP.BRep import BRep_Tool
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_IN,TopAbs_OUT
from OCP.gp import gp_Pnt2d

from UI.model.trim_polynomial_spline_polygon import trim_polynomial_with_polygon
from test_planar_spline_patch import integrated_area
from test_polygonal_spline_range import original
from test_restore_holed_polygonal_domain import holed_polygon
from test_round_face_modifications import _brep
from UI.model.surface_body import SurfaceBody


def polygon(vertices,z=4.):
    return cad.Face(cad.Wire.make_polygon([(u,v,z) for u,v in vertices],close=True))


def state(face,u,v):
    return BRepClass_FaceClassifier(face.wrapped,gp_Pnt2d(u,v),1.e-7).State()


class TrimPolynomialSplinePolygonTest(unittest.TestCase):
    def test_keep_clips_a_polygon_across_original_trim_and_multiple_native_knots(self):
        source=original(True)
        before=_brep(source.face)
        profile=polygon(((2.,-1.),(8.5,1.5),(7.8,5.5),(2.4,5.6)))
        result=trim_polynomial_with_polygon(source,profile,'keep').face
        self.assertTrue(result.is_valid)
        self.assertEqual(result.geom_type,cad.GeomType.BSPLINE)
        self.assertGreaterEqual(len(result.edges()),5)
        self.assertLess(integrated_area(result),integrated_area(source.face))
        self.assertEqual(state(result,.5,.4),TopAbs_IN)
        self.assertEqual(state(result,.68,.74),TopAbs_OUT)
        self.assertEqual(state(result,.5,.06),TopAbs_OUT)
        initial,trimmed=(BRep_Tool.Surface_s(face.wrapped) for face in (source.face,result))
        for u,v in ((.31,.36),(.43,.41),(.67,.59)):
            self.assertLess(initial.Value(u,v).Distance(trimmed.Value(u,v)),1.e-7)
        self.assertEqual(_brep(source.face),before)

    def test_remove_creates_a_polygonal_hole_on_the_same_brep_support(self):
        source=original(False)
        profile=polygon(((3.,3.),(5.,3.1),(5.1,4.4),(3.3,4.1)))
        cut=trim_polynomial_with_polygon(source,profile,'remove').face
        keep=trim_polynomial_with_polygon(source,profile,'keep').face
        self.assertTrue(cut.is_valid)
        self.assertEqual(len(cut.inner_wires()),1)
        self.assertEqual(len(cut.outer_wire().edges()),4)
        self.assertAlmostEqual(integrated_area(source.face)-integrated_area(cut),integrated_area(keep),places=7)
        self.assertEqual(state(cut,.43,.47),TopAbs_OUT)
        self.assertEqual(state(cut,.6,.6),TopAbs_IN)

    def test_rotated_source_and_parallel_sketch_keep_original_location_and_normal(self):
        source=original(False)
        profile=polygon(((3.,3.),(5.,3.1),(5.1,4.4),(3.3,4.1)))
        original_area=integrated_area(trim_polynomial_with_polygon(source,profile,'keep').face)
        pose=cad.Location((8.,2.,-5.),(16.,38.,29.))
        placed=SurfaceBody(-source.face.moved(pose))
        result=trim_polynomial_with_polygon(placed,profile.moved(pose),'keep').face
        self.assertEqual(result.wrapped.Orientation(),placed.face.wrapped.Orientation())
        self.assertAlmostEqual(integrated_area(result),original_area,places=7)

    def test_rejects_grazing_or_external_hole_tilt_curves_and_empty_clip(self):
        source=original(True)
        with self.assertRaisesRegex(ValueError,'strictly inside'):
            trim_polynomial_with_polygon(source,polygon(((0.,0.),(8.,0.),(5.,4.))),'remove')
        far=polygon(((20.,20.),(23.,20.),(23.,25.),(20.,25.)))
        with self.assertRaisesRegex(ValueError,'does not enclose'):
            trim_polynomial_with_polygon(source,far,'keep')
        tilted=polygon(((3.,3.),(5.,3.),(5.,4.),(3.,4.))).moved(cad.Location((0.,0.,0.),(15.,0.,0.)))
        with self.assertRaisesRegex(ValueError,'parallel'):
            trim_polynomial_with_polygon(source,tilted,'keep')
        disk=cad.Face(cad.Wire([cad.Edge.make_circle(1.,plane=cad.Plane(origin=(4.,4.,4.)))]))
        with self.assertRaisesRegex(ValueError,'straight-edged'):
            trim_polynomial_with_polygon(source,disk,'keep')
        with self.assertRaisesRegex(ValueError,'without holes'):
            trim_polynomial_with_polygon(SurfaceBody(holed_polygon()),far,'keep')
