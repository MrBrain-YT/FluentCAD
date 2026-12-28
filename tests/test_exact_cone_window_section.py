"""Finite ellipse branches on one true conical UV opening, not a cylinder fit."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.exact_cone_window_section import exact_cone_window_sections
from test_planar_patch_surface import _brep
from test_sketch_conical_opening_point import opened


def plate(semi, *, center=3., tilt=.28, phase=1.2, width=28.):
    x,y = tilt*math.cos(phase),tilt*math.sin(phase)
    frame = cad.Plane(origin=(0.,0.,center*math.cos(semi)),x_dir=(1.,0.,x),z_dir=(-x,-y,1.))
    return cad.Face.make_rect(width,width,frame)


def section_point(u,semi, *, center=3., tilt=.28, phase=1.2):
    # Independent world-coordinate equation z=H+tilt*cos(u-phase)*r.
    # On a cone r=4+z*tan(semi), not the radius at a sampled station.
    direction = tilt*math.cos(u-phase)
    z = (center*math.cos(semi)+4.*direction)/(1.-direction*math.tan(semi))
    r = 4.+z*math.tan(semi)
    return cad.Vector(r*math.cos(u),r*math.sin(u),z)


class ExactConeWindowSectionTest(TestCase):
    def assert_geometry(self, shape, sheet, parts, intervals, semi, *, center=3., phase=1.2, pose=None):
        self.assertEqual(len(parts),2)
        for part,(start,end) in zip(parts,intervals,strict=True):
            self.assertEqual(part.edge.geom_type,cad.GeomType.ELLIPSE)
            self.assertFalse(part.edge.is_closed)
            points = [section_point(u,semi,center=center,phase=phase) for u in (start,end)]
            if pose is not None:
                points = [cad.Vertex(*p).moved(pose).center() for p in points]
            for t,point in enumerate(points):
                self.assertLess((part.edge.position_at(t)-point).length,2.e-6)
            for t,role,edge in ((0.,part.start,part.start_edge),(1.,part.end,part.end_edge)):
                end_vertex = cad.Vertex(*part.edge.position_at(t))
                self.assertEqual(sum(member.is_same(edge) for member in shape.edges()),1)
                self.assertEqual(sum(member.distance_to(end_vertex) <= 2.e-6 for member in shape.edges()),1)
                self.assertLess(edge.distance_to(end_vertex),2.e-6)
                owner_wire = shape.outer_wire() if role.startswith('sector-') else shape.inner_wires()[0]
                self.assertTrue(any(member.is_same(edge) for member in owner_wire.edges()))
                self.assertEqual(edge.geom_type,cad.GeomType.CIRCLE if role.endswith('-rim') else cad.GeomType.LINE)
            for station in (0.,.19,.47,.86,1.):
                p = part.edge.position_at(station)
                vertex = cad.Vertex(*p)
                self.assertLess(vertex.distance_to(shape),2.e-6)
                self.assertLess(vertex.distance_to(sheet),2.e-6)
                if pose is not None:
                    p = vertex.moved(pose.inverse()).center()
                self.assertAlmostEqual(math.hypot(p.X,p.Y),4.+p.Z*math.tan(semi),places=7)

    def test_native_rail_endpoints_vary_with_frustum_slope_and_leave_real_gap(self):
        for semi in (.34,-.26):
            with self.subTest(semi=semi):
                face = opened(semi,angular=(0.,3.1),window=(.7,1.6,2.,5.5))
                sheet = plate(semi)
                before = _brep(face),_brep(sheet)
                parts = exact_cone_window_sections(face,sheet)
                self.assert_geometry(face,sheet,parts,((0.,.7),(1.6,3.1)),semi)
                self.assertEqual([(p.start,p.end) for p in parts],
                                 [('sector-start','window-start-rail'),('window-end-rail','sector-end')])
                missing = cad.Vertex(*section_point(1.2,semi))
                self.assertGreater(min(p.edge.distance_to(missing) for p in parts),1.)
                self.assertEqual((_brep(face),_brep(sheet)),before)

    def test_rim_to_rail_replays_orientation_after_rigid_pose_and_operand_swap(self):
        semi = .34
        root = 1.2-math.acos((4.15-3.)*math.cos(semi)/(.28*(4.+4.15*math.sin(semi))))
        pose = cad.Pos(19.,-13.,36.)*cad.Rot(35.,-17.,48.)
        face = -opened(semi,angular=(0.,3.1),window=(.2,1.6,4.15,5.5)).moved(pose)
        sheet = -plate(semi).moved(pose)
        parts = exact_cone_window_sections(sheet,face)
        self.assert_geometry(face,sheet,parts,((0.,root),(1.6,3.1)),semi,pose=pose)
        self.assertEqual((parts[0].end,parts[1].start),('window-first-rim','window-end-rail'))

    def test_both_transverse_crossings_of_one_rim_remain_two_directed_ends(self):
        semi = .34
        face = opened(semi,angular=(0.,3.1),window=(.18,2.3,4.15,5.5))
        for center in (3.,3.08):
            with self.subTest(center=center):
                sheet = plate(semi,center=center)
                parts = exact_cone_window_sections(face,sheet)
                span = math.acos((4.15-center)*math.cos(semi)/(.28*(4.+4.15*math.sin(semi))))
                self.assert_geometry(face,sheet,parts,((0.,1.2-span),(1.2+span,3.1)),semi,center=center)
                self.assertEqual((parts[0].end,parts[1].start),('window-first-rim','window-first-rim'))
                self.assertTrue(parts[0].end_edge.is_same(parts[1].start_edge))
                self.assertGreater((parts[0].edge.position_at(1.)-parts[1].edge.position_at(0.)).length,2.)

    def test_rim_to_rail_transition_changes_only_the_physical_entry_donor(self):
        semi = .34
        wall = opened(semi,angular=(0.,3.1),window=(.2,1.6,4.15,5.5))
        initial = exact_cone_window_sections(wall,plate(semi))
        adjacent = exact_cone_window_sections(wall,plate(semi,center=3.03))
        changed = exact_cone_window_sections(wall,plate(semi,center=3.35))
        self.assertEqual((initial[0].end,adjacent[0].end,changed[0].end),
                         ('window-first-rim','window-first-rim','window-start-rail'))
        self.assertTrue(initial[0].end_edge.is_same(adjacent[0].end_edge))
        self.assertFalse(initial[0].end_edge.is_same(changed[0].end_edge))
        self.assertTrue(initial[0].start_edge.is_same(changed[0].start_edge))
        self.assertTrue(initial[1].start_edge.is_same(changed[1].start_edge))
        self.assertTrue(initial[1].end_edge.is_same(changed[1].end_edge))

    def test_exact_rail_rim_corner_has_no_unique_donor(self):
        semi, rail, rim = .34,.2,4.15
        center = rim-.28*(4.+rim*math.sin(semi))*math.cos(rail-1.2)/math.cos(semi)
        wall = opened(semi,angular=(0.,3.1),window=(rail,1.6,rim,5.5))
        with self.assertRaisesRegex(ValueError,'clear boundary interiors'):
            exact_cone_window_sections(wall,plate(semi,center=center))


    def test_missing_cut_tangency_outer_rim_and_partial_plate_fail_closed(self):
        semi = .34
        tangent = section_point(1.2,semi).Z/math.cos(semi)
        base = opened(semi,angular=(0.,3.1),window=(.7,1.6,2.,5.5))
        for face,sheet,reason in (
            (opened(semi),plate(semi),'finite conical sector'),
            (opened(semi,angular=(0.,3.1),window=(.7,1.6,tangent,5.5)),plate(semi),'window once'),
            (opened(semi,angular=(0.,3.1),window=(.7,1.6,.3,1.)),plate(semi),'window once'),
            (base,plate(semi,center=5.8),'outer rims'),
            (base,plate(semi,width=7.),'strictly contain'),
        ):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError,reason):
                exact_cone_window_sections(face,sheet)
