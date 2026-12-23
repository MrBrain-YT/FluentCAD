"""Endpoint-span continuation preserves every original B-spline knot branch."""

import unittest

import build123d as cad
import numpy as np
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace
from OCP.GeomConvert import GeomConvert_BSplineSurfaceToBezierSurface
from OCP.gp import gp_Pnt

from UI.model.bezier_polygon_continuation import bezier_continuation_sides,continue_bezier_polygon
from UI.model.bspline_polynomial_continuation import _extended_axis,extended_bspline_chart
from UI.model.polynomial_surface_chart import finite_polynomial_chart
from UI.model.surface_body import SurfaceBody
from test_planar_spline_patch import integrated_area
from test_polygonal_spline_offset import polynomial_face
from test_polygonal_spline_range import original
from test_round_face_modifications import _brep


class BSplinePolygonContinuationTest(unittest.TestCase):
    def test_nonuniform_knots_remain_at_original_stations_and_end_cells_continue_exactly(self):
        initial=finite_polynomial_chart(polynomial_face(bspline=True))
        native=initial.support.Copy()
        point=native.Pole(3,2)
        native.SetPole(3,2,gp_Pnt(point.X(),point.Y(),point.Z()+.65))
        body=cad.Face(BRepBuilderAPI_MakeFace(native,0.,1.,0.,1.,1.e-7).Face())
        initial=finite_polynomial_chart(body)
        bounds=(-.12,1.14,-.1,1.17)
        expanded=extended_bspline_chart(initial,bounds)
        a,b,c,d=bounds
        np.testing.assert_allclose(sorted(set(expanded.knots[0])),[0.,(.34-a)/(b-a),1.],atol=1.e-13)
        np.testing.assert_allclose(sorted(set(expanded.knots[1])),[0.,(.57-c)/(d-c),1.],atol=1.e-13)
        self.assertEqual(expanded.degrees,initial.degrees)
        for old_u,old_v in ((.01,.91),(.33,.56),(.36,.58),(.8,.1)):
            expected=np.array(initial.support.Value(old_u,old_v).Coord())
            actual=np.array(expanded.support.Value((old_u-a)/(b-a),(old_v-c)/(d-c)).Coord())
            np.testing.assert_allclose(actual,expected,atol=1.e-8)
        converter=GeomConvert_BSplineSurfaceToBezierSurface(initial.support)
        for old_u,old_v,iu,iv,u0,u1,v0,v1 in (
                (1.1,-.04,2,1,.34,1.,0.,.57),(-.08,1.12,1,2,0.,.34,.57,1.),
                (1.1,1.12,2,2,.34,1.,.57,1.),(-.08,-.04,1,1,0.,.34,0.,.57)):
            cell=converter.Patch(iu,iv)
            expected=np.array(cell.Value((old_u-u0)/(u1-u0),(old_v-v0)/(v1-v0)).Coord())
            actual=np.array(expanded.support.Value((old_u-a)/(b-a),(old_v-c)/(d-c)).Coord())
            np.testing.assert_allclose(actual,expected,atol=1.e-8)

    def test_changed_strip_is_native_bspline_and_keeps_both_source_and_normal_sign(self):
        source=original(True)
        reference,minimum,maximum,_=bezier_continuation_sides(source,bspline=True)[0]
        pose=cad.Location((9.,-5.,17.),(23.,-33.,45.))
        placed=SurfaceBody(-source.face.moved(pose))
        frozen=_brep(placed.face)
        result,strip=continue_bezier_polygon(placed,reference,(minimum+maximum)*.5,bspline=True)
        self.assertTrue(result.face.is_valid)
        self.assertEqual(result.face.geom_type,cad.GeomType.BSPLINE)
        self.assertEqual(result.face.wrapped.Orientation(),placed.face.wrapped.Orientation())
        self.assertAlmostEqual(integrated_area(result.face)-integrated_area(placed.face),integrated_area(strip),places=7)
        self.assertEqual(_brep(placed.face),frozen)

    def test_type_explicit_no_fake_extension_and_bad_basis_fail_closed(self):
        source=original(True)
        ref,minimum,maximum,_=bezier_continuation_sides(source,bspline=True)[0]
        with self.assertRaisesRegex(ValueError,'nonrational Bézier'):
            continue_bezier_polygon(source,ref,(minimum+maximum)*.5)
        with self.assertRaisesRegex(ValueError,'still within'):
            continue_bezier_polygon(source,ref,minimum*.5,bspline=True)
        with self.assertRaisesRegex(ValueError,'20%'):
            continue_bezier_polygon(source,ref,maximum+.2,bspline=True)
        # A full-multiplicity interior break gives coincident collocation
        # stations. The reviewed smooth-end recipe rejects that basis.
        with self.assertRaisesRegex(ValueError,'ill-conditioned'):
            _extended_axis((0.,0.,0.,.5,.5,.5,1.,1.,1.),2,-.1,1.1)
