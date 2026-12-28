"""Cone taper, two physical windows and independently verified donor changes."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.exact_cone_window_section import exact_cone_two_window_sections, exact_cone_window_sections
from UI.model.sketch_conical_opening_point import conical_openings_with_wires
from test_exact_cone_window_section import plate
from test_piecewise_cone_closest import cone
from test_planar_patch_surface import _brep
from test_spline_projection_openings import with_openings


def windowed_frustum(*, two=True):
    stock = cad.Solid.make_cone(8.,11.,12.,angle=200.)
    windows = ((15.,35.,3.,8.),(70.,130.,7.2,9.))
    for a,b,lo,hi in windows[:2 if two else 1]:
        cutter = cad.Solid.make_cylinder(14.,hi-lo,angle=b-a).moved(cad.Pos(0.,0.,lo)*cad.Rot(0.,0.,a))
        stock = stock.cut(cutter)
    wall, = (face for face in stock.faces() if face.geom_type == cad.GeomType.CONE)
    return stock,wall


def section_plate(intercept=4.,width=50.):
    phase = math.radians(100.)
    x,y = .35*math.cos(phase),.35*math.sin(phase)
    frame = cad.Plane(origin=(0.,0.,intercept),x_dir=(1.,0.,x),z_dir=(-x,-y,1.))
    return cad.Face.make_rect(width,width,frame)


def world(u,intercept=4.):
    a = math.radians(u)
    c = math.cos(a-math.radians(100.))
    z = (intercept+2.8*c)/(1.-.0875*c)
    r = 8.+.25*z
    return cad.Vector(r*math.cos(a),r*math.sin(a),z)


class ExactConeTwoWindowSectionTest(TestCase):
    def assert_section(self, wall, plate, arcs, angles, *, intercept=4., pose=None):
        self.assertEqual(len(arcs),3)
        _,_,_,_,ordered = conical_openings_with_wires(wall,2)
        for arc,(lo,hi) in zip(arcs,angles,strict=True):
            self.assertEqual(arc.edge.geom_type,cad.GeomType.ELLIPSE)
            self.assertFalse(arc.edge.is_closed)
            points = [world(u,intercept) for u in (lo,hi)]
            if pose is not None:
                points = [cad.Vertex(*p).moved(pose).center() for p in points]
            ends = ((arc.start_window,arc.start,arc.start_edge),(arc.end_window,arc.end,arc.end_edge))
            for t,(point,(index,role,edge)) in enumerate(zip(points,ends,strict=True)):
                self.assertLess((arc.edge.position_at(t)-point).length,2.e-6)
                wire = wall.outer_wire() if index is None else ordered[index][1]
                self.assertEqual(sum(member.is_same(edge) for member in wire.edges()),1)
                self.assertEqual(edge.geom_type,cad.GeomType.CIRCLE if role.endswith('-rim') else cad.GeomType.LINE)
                actual = cad.Vertex(*arc.edge.position_at(t))
                self.assertEqual(sum(member.distance_to(actual) <= 2.e-6 for member in wall.edges()),1)
                self.assertLess(edge.distance_to(actual),2.e-6)
            for fraction in (0.,.26,.53,.88,1.):
                vertex = cad.Vertex(*arc.edge.position_at(fraction))
                self.assertLess(vertex.distance_to(wall),2.e-6)
                self.assertLess(vertex.distance_to(plate),2.e-6)

    def test_tapered_solid_has_three_arcs_in_both_states_but_real_donors_change(self):
        stock,wall = windowed_frustum()
        self.assertTrue(stock.is_valid)
        self.assertEqual(len(wall.inner_wires()),2)
        low,high = section_plate(),section_plate(4.35)
        before = _brep(wall),_brep(low),_brep(high)
        first = exact_cone_two_window_sections(wall,low)
        later = exact_cone_two_window_sections(wall,high)
        self.assert_section(wall,low,first,((0.,15.),(35.,78.89857903224167),(121.10142096775833,200.)))
        self.assert_section(wall,high,later,((0.,15.),(35.,70.),(130.,200.)),intercept=4.35)
        self.assertEqual([(a.start_window,a.end_window) for a in first],[(None,0),(0,1),(1,None)])
        self.assertEqual((first[1].end,first[2].start),('window-first-rim','window-first-rim'))
        self.assertTrue(first[1].end_edge.is_same(first[2].start_edge))
        self.assertEqual((later[1].end,later[2].start),('window-start-rail','window-end-rail'))
        self.assertFalse(later[1].end_edge.is_same(later[2].start_edge))
        self.assertFalse(first[1].end_edge.is_same(later[1].end_edge))
        self.assertFalse(first[2].start_edge.is_same(later[2].start_edge))
        for i,key in ((0,'start_edge'),(0,'end_edge'),(1,'start_edge'),(2,'end_edge')):
            self.assertTrue(getattr(first[i],key).is_same(getattr(later[i],key)))
        self.assertEqual((_brep(wall),_brep(low),_brep(high)),before)

    def test_pose_face_and_operand_reversal_keep_both_original_window_identities(self):
        _, wall = windowed_frustum()
        pose = cad.Pos(24.,-13.,41.)*cad.Rot(19.,-39.,65.)
        wall, sheet = -wall.moved(pose), -section_plate().moved(pose)
        parts = exact_cone_two_window_sections(sheet,wall)
        self.assert_section(wall,sheet,parts,((0.,15.),(35.,78.89857903224167),(121.10142096775833,200.)),pose=pose)
        self.assertEqual([(p.start_window,p.end_window) for p in parts],[(None,0),(0,1),(1,None)])
        self.assertTrue(parts[1].end_edge.is_same(parts[2].start_edge))

    def test_refuses_missing_contact_overlapping_azimuth_and_single_window_dispatch(self):
        semi = .34
        small = cone(u=(0.,3.1),v=(0.,6.),semi=semi)
        stacked = with_openings(small,((.3,.9,.5,1.3),(.55,1.2,4.1,5.1)))
        disjoint_but_missed = with_openings(small,((.3,.9,.5,1.3),(1.6,2.1,3.,5.3)))
        one = with_openings(small,((.7,1.6,2.,5.5),))
        for face,reason in ((stacked,'positive angular separator'),
                            (disjoint_but_missed,'cross the window once'),
                            (one,'two separate internal')):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError,reason):
                exact_cone_two_window_sections(face,plate(semi))
        _, wall = windowed_frustum()
        with self.assertRaisesRegex(ValueError,'one strictly internal'):
            exact_cone_window_sections(wall,section_plate())
        with self.assertRaisesRegex(ValueError,'strictly contain'):
            exact_cone_two_window_sections(wall,section_plate(width=15.))
