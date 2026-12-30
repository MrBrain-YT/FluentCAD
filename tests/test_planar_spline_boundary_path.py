"""Certified exact nearest curve when both feet slide along one native Bezier."""
from unittest import TestCase

import build123d as cad

from UI.model.sketch_planar_native_closest import closest_native_planar_point
from UI.model.sketch_planar_spline_boundary_path import closest_line_on_native_spline_boundary
from test_native_planar_spline_closest import rational_trim


class PlanarSplineBoundaryPathTest(TestCase):
    def assert_curve_feet(self,line,face,result):
        self.assertEqual(result.edge.geom_type,cad.GeomType.BEZIER)
        self.assertFalse(result.edge.is_closed)
        for t in (0.,.11,.29,.5,.71,.89,1.):
            foot=closest_native_planar_point(line.position_at(t),face)
            self.assertLess(result.edge.distance_to(cad.Vertex(*foot)),2.e-7)
            if t in (0.,1.):
                self.assertLess((result.edge.position_at(t)-foot).length,2.e-7)

    def test_exact_native_weighted_span_and_reversed_source_in_a_rigid_pose(self):
        face,top,_=rational_trim()
        line=cad.Edge.make_line((-1.,5.6,4.),(1.,5.6,4.))
        proof=closest_line_on_native_spline_boundary(line,face)
        self.assertTrue(proof.donor.is_same(next(edge for edge in face.edges()
                                                 if edge.geom_type==cad.GeomType.BEZIER)))
        self.assert_curve_feet(line,face,proof)
        pose=cad.Pos(18.,-23.,12.)*cad.Rot(11.,-35.,22.)
        actual=face.moved(pose)
        moved=line.moved(pose).reversed()
        other=closest_line_on_native_spline_boundary(moved,actual)
        self.assert_curve_feet(moved,actual,other)
        self.assertLess((other.edge.position_at(0.)-proof.edge.moved(pose).position_at(1.)).length,2.e-7)
        self.assertAlmostEqual(other.edge.length,proof.edge.length,places=7)

    def test_refuses_material_crossing_competing_boundary_and_wrong_donor(self):
        face,_,_=rational_trim()
        for start,end in ((-1.,1.),(-5.,1.)):
            if start==-1.:
                line=cad.Edge.make_line((start,0.,4.),(end,0.,4.))
            else:
                line=cad.Edge.make_line((start,5.6,4.),(end,5.6,4.))
            with self.assertRaises(ValueError):
                closest_line_on_native_spline_boundary(line,face)
        line=cad.Edge.make_line((-1.,5.6,4.),(1.,5.6,4.))
        wrong=next(edge for edge in face.edges() if edge.geom_type==cad.GeomType.LINE)
        with self.assertRaises(ValueError):
            closest_line_on_native_spline_boundary(line,face,expected_donor=wrong)
