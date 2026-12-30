"""Numerical, native finite-face nearest witnesses and approximate chart curves."""
from unittest import TestCase

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.sketch_generic_trimmed_closest import (
    closest_generic_trimmed_point, approximate_generic_trimmed_curve, _whole_path_inside,
)
from test_chamfered_rational_bspline_point_projection import TRIMMED, bevel_query
from test_exact_spline_spline_outer_chamfer import polygonal_face
from test_sketch_rational_bspline_point_projection import chart, normal_query, face
from test_spline_projection_openings import with_openings
from test_planar_patch_surface import _brep
from test_tracked_physical_seam_sections import revolved_body


def mixed_trim():
    surface=chart()
    # Chamfer plus two independently authored openings: no single
    # specialized rectangular-hole or chamfer recipe covers the fixture.
    target=with_openings(polygonal_face(surface,TRIMMED),
                         ((2.65,3.,-.7,-.3),(4.1,4.4,-.65,-.25)))
    return surface,target


class GenericTrimmedClosestTest(TestCase):
    def assert_foot(self,source,target,expected,role):
        result=closest_generic_trimmed_point(source,target)
        self.assertEqual(result.role,role)
        self.assertLess((result.point-expected).length,3.e-6)
        self.assertAlmostEqual(result.distance,target.distance_to(cad.Vertex(*source)),places=6)
        self.assertLess(target.distance_to(cad.Vertex(*result.point)),3.e-6)
        return result

    def test_composed_freeform_trim_material_hole_edge_chamfer_and_corner(self):
        surface,target=mixed_trim()
        before=_brep(target)
        interior,query=normal_query(surface,(3.5,-.4),.12)
        self.assertFalse(self.assert_foot(query,target,interior,'surface').owners)
        removed,query=normal_query(surface,(4.38,-.4),.12)
        hole=closest_generic_trimmed_point(query,target)
        self.assertEqual(hole.role,'edge')
        self.assertEqual(len(hole.owners),1)
        self.assertTrue(any(hole.owners[0].is_same(edge) for wire in target.inner_wires() for edge in wire.edges()))
        self.assertGreater((hole.point-removed).length,.02)
        self.assertLess(hole.owners[0].distance_to(cad.Vertex(*hole.point)),3.e-6)
        _,expected,query=bevel_query(surface,*TRIMMED[2:4],.37)
        bevel=self.assert_foot(query,target,expected,'edge')
        self.assertTrue(any(bevel.owners[0].is_same(edge) for edge in target.outer_wire().edges()))
        expected,query=normal_query(surface,(2.65,-.3),.12)
        corner=self.assert_foot(query,target,expected,'vertex')
        self.assertTrue(any(corner.owners[0].is_same(vertex) for vertex in target.vertices()))
        self.assertEqual(_brep(target),before)

    def test_rigid_pose_and_reversed_face_do_not_choose_a_different_foot(self):
        surface,target=mixed_trim()
        expected,query=normal_query(surface,(3.5,-.4),.12)
        pose=cad.Pos(4.,-7.,13.)*cad.Rot(23.,31.,-17.)
        moved=target.moved(pose)
        transform=lambda point: cad.Vertex(*point).moved(pose).center()
        for candidate in (moved,-moved):
            self.assert_foot(transform(query),candidate,transform(expected),'surface')

    def test_distinct_equal_feet_and_periodic_continuum_refuse(self):
        folded=chart(folded=True)
        left=cad.Vector(folded.Value(2.65,.5).Coord())
        with self.assertRaises(ValueError):
            closest_generic_trimmed_point(cad.Vector(0.,left.Y,4.),face(folded))
        cylinder=cad.Solid.make_cylinder(4.,6.)
        side,=(item for item in cylinder.faces() if item.geom_type==cad.GeomType.CYLINDER)
        with self.assertRaises(ValueError):
            closest_generic_trimmed_point(cad.Vector(0.,0.,3.),side)
        self.assert_foot(cad.Vector(6.,0.,3.),side,cad.Vector(4.,0.,3.),'surface')

    def test_generated_revolution_nearest_interior_is_not_a_chart_seam_owner(self):
        wall,=(item for item in revolved_body().faces() if item.geom_type==cad.GeomType.REVOLUTION)
        expected=wall.position_at(.32,.43)
        normal=wall.normal_at(.32,.43)
        self.assert_foot(expected+normal*.08,wall,expected,'surface')

    def test_invalid_queries_and_oversize_model_are_not_accepted(self):
        _,target=mixed_trim()
        for wrong in ((1.,2.,3.),cad.Vector(100001.,0.,0.)):
            with self.assertRaises(ValueError):
                closest_generic_trimmed_point(wrong,target)
        with self.assertRaises(ValueError):
            closest_generic_trimmed_point(cad.Vector(0.,0.,0.),cad.Edge.make_line((0.,0.,0.),(1.,0.,0.)))


class ApproximateGenericTrimmedCurveTest(TestCase):
    def test_native_pcurve_on_mixed_trim_preserves_direction_and_measured_nearest_error(self):
        _,target=mixed_trim()
        source=cad.Edge.make_line((-2.3,.9,.5),(1.2,.9,.8))
        before=(_brep(source),_brep(target))
        forward=approximate_generic_trimmed_curve(source,target,tolerance=.01)
        self.assertEqual(forward.edge.geom_type,cad.GeomType.BSPLINE)
        self.assertLessEqual(forward.max_reviewed_error,forward.tolerance)
        self.assertGreater(forward.reviewed_stations,33)
        self.assertLessEqual(forward.reviewed_stations,257)
        reverse=approximate_generic_trimmed_curve(source.reversed(),target,tolerance=.01)
        self.assertEqual(reverse.reviewed_stations,forward.reviewed_stations)
        a,b=(BRepAdaptor_Curve(item.edge.wrapped) for item in (forward,reverse))
        # Independent held-out stations check source correspondence and
        # actual face distance beyond the adaptive interpolation grid.
        for t in (0.,.043,.171,.282,.493,.711,.846,.937,1.):
            p=cad.Vector(a.Value(t).Coord())
            r=cad.Vector(b.Value(1.-t).Coord())
            nearest=closest_generic_trimmed_point(source.position_at(t),target)
            self.assertLess((p-nearest.point).length,.01)
            self.assertLess((p-r).length,3.e-6)
            self.assertLess(target.distance_to(cad.Vertex(*p)),3.e-6)
        self.assertEqual((_brep(source),_brep(target)),before)

    def test_real_hole_tie_and_periodic_chart_are_not_smoothed_away(self):
        plate=cad.Solid.make_box(8.,6.,.4,cad.Plane(origin=(-4.,-3.,0.)))
        cutter=cad.Solid.make_box(2.,2.,1.,cad.Plane(origin=(-1.,-1.,-.3)))
        target,=(item for item in plate.cut(cutter).faces()
                  if item.geom_type==cad.GeomType.PLANE and abs(item.center().Z-.4)<1.e-7)
        source=cad.Edge.make_line((-3.,0.,1.4),(3.,0.,1.4))
        with self.assertRaises(ValueError):
            approximate_generic_trimmed_curve(source,target)
        cylinder=cad.Solid.make_cylinder(4.,6.)
        side,=(item for item in cylinder.faces() if item.geom_type==cad.GeomType.CYLINDER)
        with self.assertRaises(ValueError):
            approximate_generic_trimmed_curve(source,side)

    def test_bad_tolerance_and_collapsed_nearest_path_refuse(self):
        _,target=mixed_trim()
        source=cad.Edge.make_line((-2.3,.9,.5),(1.2,.9,.8))
        for tolerance in (True,0.,.1,float('nan')):
            with self.assertRaises(ValueError):
                approximate_generic_trimmed_curve(source,target,tolerance=tolerance)
        planar=cad.Face.make_rect(4.,4.)
        vertical=cad.Edge.make_line((.2,.3,1.),(.2,.3,3.))
        with self.assertRaises(ValueError):
            approximate_generic_trimmed_curve(vertical,planar)

    def test_native_trim_check_rejects_even_short_gap_between_sample_stations(self):
        plate=cad.Solid.make_box(8.,6.,.4,cad.Plane(origin=(-4.,-3.,0.)))
        cutter=cad.Solid.make_box(.008,2.,1.,cad.Plane(origin=(.123,-1.,-.3)))
        target,=(item for item in plate.cut(cutter).faces()
                  if item.geom_type==cad.GeomType.PLANE and abs(item.center().Z-.4)<1.e-7)
        crossing=cad.Edge.make_line((-3.,0.,.4),(3.,0.,.4))
        self.assertTrue(all(target.distance_to(cad.Vertex(*crossing.position_at(i/32)))<1.e-7 for i in range(33)))
        with self.assertRaisesRegex(ValueError,'leaves or splits'):
            _whole_path_inside(crossing,target)
