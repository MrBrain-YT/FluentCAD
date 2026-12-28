"""Two independent physical UV cuts keep their own ellipse endpoint roles."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.exact_cylinder_two_window_section import (
    SectorSectionEndpoint, exact_two_window_sector_sections,
)
from test_cylinder_opening_plane_section import inclined
from test_planar_patch_surface import _brep
from test_round_guide_path_sweep import cylinder
from test_sketch_cylindrical_point_projection import polar
from test_spline_projection_openings import with_openings


def two_windows(bounds=(0., 3.1), openings=((.3, 1., 6.1, 7.2), (2., 2.7, 6.1, 7.2))):
    return with_openings(cylinder(bounds, (4.7, 7.8)), openings)


class TwoWindowSectorSectionTest(TestCase):
    def assert_section(self, parts, expected, wall, plate, *, phase=1.5, center=5., pose=None):
        self.assertEqual(len(parts), 3)
        for part, (lower, upper) in zip(parts, expected, strict=True):
            self.assertEqual(part.edge.geom_type, cad.GeomType.ELLIPSE)
            self.assertFalse(part.edge.is_closed)
            points = [polar(5., u, center + 2. * math.cos(u - phase)) for u in (lower, upper)]
            if pose is not None:
                points = [cad.Vertex(*p).moved(pose).center() for p in points]
            for t, point in enumerate(points):
                self.assertLess((part.edge.position_at(t) - point).length, 2.e-6)
            for station, boundary in ((0., part.start_edge), (1., part.end_edge)):
                end = cad.Vertex(*part.edge.position_at(station))
                self.assertEqual(sum(side.is_same(boundary) for side in wall.edges()), 1)
                self.assertLess(boundary.distance_to(end), 2.e-6)
                self.assertEqual(sum(side.distance_to(end) <= 2.e-6 for side in wall.edges()), 1)
            for fraction in (0., .29, .72, 1.):
                vertex = cad.Vertex(*part.edge.position_at(fraction))
                self.assertLess(vertex.distance_to(wall), 2.e-6)
                self.assertLess(vertex.distance_to(plate), 2.e-6)

    def test_native_rims_and_rails_have_separate_roles_and_real_gaps(self):
        wall, plate = two_windows(), inclined()
        before = _brep(wall), _brep(plate)
        angle = math.acos(.55)
        parts = exact_two_window_sector_sections(wall, plate)
        self.assert_section(parts, ((0., 1.5-angle), (1., 2.), (1.5+angle, 3.1)), wall, plate)
        roles = [(p.start, p.end) for p in parts]
        pin = SectorSectionEndpoint
        self.assertEqual(roles, [(pin(None, 'sector-start'), pin(0, 'bottom')),
                                 (pin(0, 'end-rail'), pin(1, 'start-rail')),
                                 (pin(1, 'bottom'), pin(None, 'sector-end'))])
        for angle in (.77, 2.23):
            missing = cad.Vertex(*polar(5., angle, 5.+2.*math.cos(angle-1.5)))
            self.assertGreater(min(p.edge.distance_to(missing) for p in parts), .8)
        self.assertEqual((_brep(wall), _brep(plate)), before)

    def test_rigid_pose_face_reversal_and_wire_order_preserve_native_roles(self):
        windows = ((2., 2.7, 6.1, 7.2), (.3, 1., 6.1, 7.2))
        pose = cad.Pos(19., -12., 22.) * cad.Rot(23., -35., 61.)
        wall = two_windows(openings=windows).moved(pose)
        plate = inclined().moved(pose)
        parts = exact_two_window_sector_sections(-plate, -wall)
        angle = math.acos(.55)
        expected = ((0.,1.5-angle), (1.,2.), (1.5+angle,3.1))
        self.assert_section(parts, expected, wall, plate, pose=pose)
        self.assertEqual([(p.start.window,p.end.window) for p in parts], [(None,0),(0,1),(1,None)])

    def test_small_translation_preserves_both_boundary_roles(self):
        wall = two_windows()
        nominal = exact_two_window_sector_sections(wall,inclined())
        for height in (4.93, 5.07):
            plate = inclined(center=height)
            angle = math.acos((6.1-height)/2.)
            parts = exact_two_window_sector_sections(wall,plate)
            self.assert_section(parts, ((0.,1.5-angle),(1.,2.),(1.5+angle,3.1)),
                                wall,plate,center=height)
            self.assertEqual([(p.start,p.end) for p in parts], [(p.start,p.end) for p in nominal])

    def test_concrete_donors_remain_after_small_edit_and_change_at_transverse_transition(self):
        wall = two_windows()
        nominal = exact_two_window_sector_sections(wall, inclined())
        shifted = exact_two_window_sector_sections(wall, inclined(center=5.07))
        transitioned = exact_two_window_sector_sections(wall, inclined(center=5.4))
        for before, after in zip(nominal, shifted, strict=True):
            self.assertTrue(before.start_edge.is_same(after.start_edge))
            self.assertTrue(before.end_edge.is_same(after.end_edge))
        self.assertFalse(nominal[0].end_edge.is_same(transitioned[0].end_edge))
        self.assertEqual(nominal[0].end_edge.geom_type, cad.GeomType.CIRCLE)
        self.assertEqual(transitioned[0].end_edge.geom_type, cad.GeomType.LINE)
        self.assertFalse(nominal[-1].start_edge.is_same(transitioned[-1].start_edge))
        self.assertTrue(nominal[1].start_edge.is_same(transitioned[1].start_edge))
        self.assertTrue(nominal[1].end_edge.is_same(transitioned[1].end_edge))
        for group in (nominal, transitioned):
            for part in group:
                for role, edge in ((part.start, part.start_edge), (part.end, part.end_edge)):
                    if role.window is None:
                        self.assertTrue(any(member.is_same(edge) for member in wall.outer_wire().edges()))
                    else:
                        self.assertEqual(sum(any(member.is_same(edge) for member in wire.edges())
                                             for wire in wall.inner_wires()), 1)
        self.assertFalse(nominal[0].end_edge.is_same(nominal[-1].start_edge))

    def test_disjoint_windows_with_only_rail_crossings(self):
        wall = two_windows(openings=((.3,1.,5.,7.2),(2.,2.7,5.,7.2)))
        plate = inclined()
        parts = exact_two_window_sector_sections(wall,plate)
        self.assert_section(parts, ((0.,.3),(1.,2.),(2.7,3.1)), wall, plate)
        self.assertEqual([(p.start.boundary,p.end.boundary) for p in parts],
                         [('sector-start','start-rail'),('end-rail','start-rail'),('end-rail','sector-end')])

    def test_missing_window_cut_corner_and_plate_clipping_refuse_review(self):
        corner = 5.+2.*math.cos(.3-1.5)
        for openings in (((.3,1.,corner,7.2),(2.,2.7,6.1,7.2)),
                         ((.3,1.,7.1,7.4),(2.,2.7,6.1,7.2))):
            with self.subTest(openings=openings), self.assertRaisesRegex(ValueError,'boundary interiors'):
                exact_two_window_sector_sections(two_windows(openings=openings),inclined())
        with self.assertRaisesRegex(ValueError,'strictly contain'):
            exact_two_window_sector_sections(two_windows(),inclined(width=8.))

    def test_stacked_windows_are_not_independent_in_angular_order(self):
        wall = two_windows(openings=((.3,1.,5.,5.4),(.7,1.3,6.1,7.2)))
        with self.assertRaisesRegex(ValueError,'angularly separated'):
            exact_two_window_sector_sections(wall,inclined())
