"""Exact polygon restrictions and bounded side edits on finite spline charts."""

import unittest

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.BRepClass import BRepClass_FaceClassifier
from OCP.TopAbs import TopAbs_IN, TopAbs_OUT
from OCP.gp import gp_Pnt2d

from UI.model.polygonal_spline_range import polygonal_spline_sides, shift_polygonal_spline_side
from UI.model.polynomial_surface_chart import finite_polynomial_chart
from UI.model.polynomial_surface_restriction import PolynomialRestriction, build_polynomial_polygon
from UI.model.surface_body import SurfaceBody
from test_planar_patch_surface import _brep
from test_planar_spline_patch import integrated_area
from test_restore_polygonal_spline_domain import bilinear_support


POLYGON=((.16,.14),(.82,.24),(.75,.71),(.28,.84))


def boxed_surface(spline):
    support=bilinear_support(spline=spline)
    return cad.Face(BRepBuilderAPI_MakeFace(support,0.,1.,0.,1.,1.e-7).Face())


def original(spline):
    chart=finite_polynomial_chart(boxed_surface(spline))
    return SurfaceBody(build_polynomial_polygon(chart,POLYGON))


def distance_choice(source, outward):
    return next(side for side in polygonal_spline_sides(source)
                if (side.outward_mm if outward else side.inward_mm)>.4)


class PolygonalSplineRangeTest(unittest.TestCase):
    def test_diagonal_native_restriction_keeps_all_crossed_knot_spans(self):
        source=boxed_surface(True)
        chart=finite_polynomial_chart(source)
        start,end=(.08,.09),(.92,.89)
        restriction=PolynomialRestriction(chart)
        edges=list(restriction.edges(start,end))
        self.assertEqual(len(edges),3)
        points=[cad.Vertex(*chart.support.Value(*(a+(b-a)*t for a,b in zip(start,end,strict=True))).Coord())
                for t in np.linspace(0.,1.,25)]
        for point in points:
            self.assertLess(min(edge.distance_to(point) for edge in edges),1.e-7)

    def test_polynomial_polygon_has_exact_pcurves_and_expected_occupied_region(self):
        for is_spline in (False,True):
            with self.subTest(is_spline=is_spline):
                chart=finite_polynomial_chart(boxed_surface(is_spline))
                face=build_polynomial_polygon(chart,((.12,.11),(.89,.2),(.48,.9)))
                self.assertTrue(face.is_valid)
                self.assertEqual(face.geom_type,cad.GeomType.BSPLINE if is_spline else cad.GeomType.BEZIER)
                self.assertEqual(len(face.edges()),7 if is_spline else 3)
                for point,kind in (((.5,.35),TopAbs_IN),((.8,.8),TopAbs_OUT),((.06,.05),TopAbs_OUT)):
                    self.assertEqual(BRepClass_FaceClassifier(face.wrapped,gp_Pnt2d(*point),1.e-7).State(),kind)
                self.assertFalse(face.inner_wires())

    def test_extend_or_trim_changes_only_verified_exact_strip_and_not_the_original(self):
        for is_spline in (False,True):
            source=original(is_spline)
            before=_brep(source.face)
            for outward in (True,False):
                with self.subTest(is_spline=is_spline,outward=outward):
                    side=distance_choice(source,outward)
                    result,strip=shift_polygonal_spline_side(source,side.reference(),.25,outward=outward)
                    change=integrated_area(result.face)-integrated_area(source.face)
                    self.assertAlmostEqual(change if outward else -change,integrated_area(strip),places=7)
                    self.assertTrue(result.face.is_valid)
                    self.assertTrue(strip.is_valid)
                    self.assertEqual(len(polygonal_spline_sides(result)),4)
                    old,new=(BRep_Tool.Surface_s(body.face.wrapped) for body in (source,result))
                    for u,v in ((.2,.3),(.56,.19),(.63,.66)):
                        self.assertLess(old.Value(u,v).Distance(new.Value(u,v)),1.e-7)
                    self.assertEqual(_brep(source.face),before)

    def test_reference_survives_rigid_placement_and_reversed_face_sense(self):
        source=original(True)
        side=distance_choice(source,True)
        expected,_=shift_polygonal_spline_side(source,side.reference(),.18,outward=True)
        location=cad.Location((11.,-8.,4.),(36.,-17.,29.))
        placed=SurfaceBody(-source.face.moved(location))
        result,strip=shift_polygonal_spline_side(placed,side.reference(),.18,outward=True)
        self.assertEqual(result.face.wrapped.Orientation(),placed.face.wrapped.Orientation())
        self.assertEqual(strip.wrapped.Orientation(),placed.face.wrapped.Orientation())
        self.assertAlmostEqual(integrated_area(result.face),integrated_area(expected.face),places=7)

    def test_missing_edge_outside_domain_and_collapse_are_all_rejected(self):
        source=original(True)
        side=distance_choice(source,True)
        wrong={'start':[.1,.1],'end':[.2,.2]}
        with self.assertRaisesRegex(ValueError,'missing or ambiguous'):
            shift_polygonal_spline_side(source,wrong,.2,outward=True)
        with self.assertRaisesRegex(ValueError,'leave the native domain'):
            shift_polygonal_spline_side(source,side.reference(),side.outward_mm+1.,outward=True)
        with self.assertRaisesRegex(ValueError,'collapse'):
            shift_polygonal_spline_side(source,side.reference(),side.inward_mm+1.,outward=False)
        chart=finite_polynomial_chart(source.face)
        with self.assertRaisesRegex(ValueError,'strictly convex'):
            build_polynomial_polygon(chart,((.1,.1),(.85,.1),(.4,.32),(.8,.85),(.12,.8)))
        box=SurfaceBody(boxed_surface(True))
        self.assertTrue(all(side.outward_mm<1.e-7 for side in polygonal_spline_sides(box)))
