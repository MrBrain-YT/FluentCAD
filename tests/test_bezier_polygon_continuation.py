"""Exact continuation of one oblique polygon side beyond the finite Bézier range."""

import unittest

import numpy as np
import build123d as cad
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.Geom import Geom_BezierSurface
from OCP.TColgp import TColgp_Array2OfPnt
from OCP.gp import gp_Pnt

from UI.model.bezier_polygon_continuation import (
    bezier_continuation_sides,continue_bezier_polygon,extended_bezier_chart,
)
from UI.model.polynomial_surface_chart import finite_polynomial_chart
from UI.model.surface_body import SurfaceBody
from test_planar_spline_patch import integrated_area
from test_polygonal_spline_range import boxed_surface,original
from test_restore_holed_polygonal_domain import holed_polygon
from test_round_face_modifications import _brep


class BezierPolygonContinuationTest(unittest.TestCase):
    def test_added_strip_reaches_beyond_original_domain_without_touching_old_face(self):
        body=original(False)
        before=_brep(body.face)
        reference,minimum,maximum,_=bezier_continuation_sides(body)[0]
        self.assertGreater(minimum,0.)
        self.assertGreater(maximum,minimum)
        result,strip=continue_bezier_polygon(body,reference,(minimum+maximum)*.5)
        self.assertTrue(result.face.is_valid)
        self.assertEqual(result.face.geom_type,cad.GeomType.BEZIER)
        self.assertEqual(len(result.face.edges()),4)
        self.assertAlmostEqual(integrated_area(result.face)-integrated_area(body.face),
                               integrated_area(strip),places=7)
        self.assertEqual(_brep(body.face),before)

    def test_blossom_affine_map_retains_original_and_extended_polynomial_values(self):
        source=finite_polynomial_chart(boxed_surface(False))
        bounds=(-.15,1.08,-.1,1.12)
        grown=extended_bezier_chart(source,bounds)
        for a,b in ((0.,0.),(.03,.96),(.22,.56),(.5,.5),(.97,.03),(1.,1.)):
            old_u,old_v=bounds[0]+(bounds[1]-bounds[0])*a,bounds[2]+(bounds[3]-bounds[2])*b
            expected=np.array(source.support.Value(old_u,old_v).Coord())
            performed=np.array(grown.support.Value(a,b).Coord())
            np.testing.assert_allclose(performed,expected,rtol=0.,atol=1.e-8)
        self.assertEqual(grown.degrees,source.degrees)

    def test_rigid_placement_preserves_saved_reference_and_reversed_normal(self):
        source=original(False)
        ref,minimum,maximum,_=bezier_continuation_sides(source)[1]
        posed=SurfaceBody(-source.face.moved(cad.Location((18.,-9.,11.),(40.,-21.,33.))))
        first,strip1=continue_bezier_polygon(source,ref,(minimum+maximum)*.5)
        second,strip2=continue_bezier_polygon(posed,ref,(minimum+maximum)*.5)
        self.assertEqual(second.face.wrapped.Orientation(),posed.face.wrapped.Orientation())
        self.assertAlmostEqual(integrated_area(first.face),integrated_area(second.face),places=7)
        self.assertAlmostEqual(integrated_area(strip1),integrated_area(strip2),places=7)

    def test_finite_move_overshoot_bspline_or_holed_face_does_not_silently_change_mode(self):
        source=original(False)
        ref,minimum,maximum,_=bezier_continuation_sides(source)[0]
        with self.assertRaisesRegex(ValueError,'still within'):
            continue_bezier_polygon(source,ref,minimum*.5)
        with self.assertRaisesRegex(ValueError,'20%'):
            continue_bezier_polygon(source,ref,maximum+.1)
        with self.assertRaisesRegex(ValueError,'nonrational Bézier'):
            bezier_continuation_sides(original(True))
        with self.assertRaisesRegex(ValueError,'without holes'):
            bezier_continuation_sides(SurfaceBody(holed_polygon()))

    def test_bounded_extrapolation_rejects_a_fold_outside_original_rectangular_domain(self):
        net=TColgp_Array2OfPnt(1,4,1,3)
        x=(0.,1.32/3.,2.78/3.,1.)
        for i in range(4):
            for j in range(3):
                net.SetValue(i+1,j+1,gp_Pnt(9.*x[i],4.*j,.3*i*j))
        original_patch=Geom_BezierSurface(net)
        face=cad.Face(BRepBuilderAPI_MakeFace(original_patch,0.,1.,0.,1.,1.e-7).Face())
        initial=finite_polynomial_chart(face)
        self.assertLess(max(initial.derivative_bound),.8)
        with self.assertRaisesRegex(ValueError,'fold-free'):
            extended_bezier_chart(initial,(0.,1.18,0.,1.))
