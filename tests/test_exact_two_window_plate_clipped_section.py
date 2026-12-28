"""Finite plate edge witnesses supplement, never replace, the four window donors."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.exact_cylinder_two_window_section import exact_two_window_sector_sections
from UI.model.exact_two_window_plate_clipped_section import exact_plate_clipped_two_window_sector
from test_cylinder_opening_plane_section import inclined
from test_cylinder_sector_plate_clipped import plate_bounding_y,world
from test_exact_cylinder_two_window_section import two_windows
from test_planar_patch_surface import _brep


def polygon_plate(*, left=-8., right=8., low=.12, high=8.):
    x_slope = .4*math.cos(1.5)
    y_slope = .4*math.sin(1.5)
    points = [(x,y,5.+x*x_slope+y*y_slope)
              for x,y in ((left,low),(right,low),(right,high),(left,high))]
    return cad.Face(cad.Wire.make_polygon(points,close=True))


class ExactTwoWindowClippedTest(TestCase):
    def assert_same_window_donors(self, clipped, whole):
        for i in range(3):
            for slot,t in (('start',0.),('end',1.)):
                endpoint = getattr(clipped[i],slot)
                if i == 0 and slot == 'start' or i == 2 and slot == 'end':
                    continue
                self.assertFalse(endpoint.on_plate)
                self.assertEqual(endpoint.role,getattr(whole[i],slot))
                self.assertTrue(endpoint.edge.is_same(getattr(whole[i],slot+'_edge')))
                self.assertLess((clipped[i].edge.position_at(t)-whole[i].edge.position_at(t)).length,2.e-6)

    def verify_actual_plate_ends(self, parts, plate):
        for part in parts:
            self.assertEqual(part.edge.geom_type,cad.GeomType.ELLIPSE)
            self.assertFalse(part.edge.is_closed)
            for t, endpoint in enumerate((part.start,part.end)):
                if not endpoint.on_plate:
                    continue
                vertex = cad.Vertex(*part.edge.position_at(t))
                self.assertEqual(sum(side.is_same(endpoint.edge) for side in plate.edges()),1)
                self.assertLess(endpoint.edge.distance_to(vertex),2.e-6)
                self.assertEqual(endpoint.role.boundary,'plate-edge')
                self.assertIsNone(endpoint.role.window)

    def test_same_straight_plate_edge_can_own_both_exterior_ends(self):
        wall,plate = two_windows(),plate_bounding_y(.8)
        before = _brep(wall),_brep(plate)
        whole = exact_two_window_sector_sections(wall,inclined())
        parts = exact_plate_clipped_two_window_sector(wall,plate)
        cut = math.asin(.8/5.)
        self.assertTrue(parts[0].start.on_plate)
        self.assertTrue(parts[2].end.on_plate)
        self.assertTrue(parts[0].start.edge.is_same(parts[2].end.edge))
        self.assertLess((parts[0].edge.position_at(0.)-world(cut)).length,2.e-6)
        self.assertLess((parts[2].edge.position_at(1.)-world(math.pi-cut)).length,2.e-6)
        self.assert_same_window_donors(parts,whole)
        self.verify_actual_plate_ends(parts,plate)
        self.assertEqual((_brep(wall),_brep(plate)),before)

    def test_one_sided_cut_preserves_the_actual_opposite_sector_side(self):
        wall,plate = two_windows(),plate_bounding_y(.12)
        whole = exact_two_window_sector_sections(wall,inclined())
        parts = exact_plate_clipped_two_window_sector(wall,plate)
        self.assertTrue(parts[0].start.on_plate)
        self.assertFalse(parts[2].end.on_plate)
        self.assertTrue(parts[2].end.edge.is_same(whole[2].end_edge))
        self.assertLess((parts[2].edge.position_at(1.)-world(3.1)).length,2.e-6)
        self.assert_same_window_donors(parts,whole)

    def test_different_plate_edges_keep_directed_roles_under_rigid_pose_and_operand_swap(self):
        wall,plate = two_windows(),polygon_plate(left=-4.92)
        cut_start = math.asin(.12/5.)
        cut_end = math.acos(-4.92/5.)
        pose = cad.Pos(13., -24., 26.)*cad.Rot(23.,-43.,66.)
        posed_plate, posed_wall = -plate.moved(pose), -wall.moved(pose)
        parts = exact_plate_clipped_two_window_sector(posed_plate,posed_wall)
        self.assertTrue(parts[0].start.on_plate)
        self.assertTrue(parts[2].end.on_plate)
        self.assertFalse(parts[0].start.edge.is_same(parts[2].end.edge))
        for point, arc, end in ((world(cut_start),parts[0].edge,0.),(world(cut_end),parts[2].edge,1.)):
            self.assertLess((arc.position_at(end)-cad.Vertex(*point).moved(pose).center()).length,2.e-6)
        self.verify_actual_plate_ends(parts,posed_plate)
        self.assert_same_window_donors(parts,exact_two_window_sector_sections(posed_wall,inclined().moved(pose)))

    def test_refuses_whole_plate_boundary_ties_and_loss_of_window_crossing(self):
        wall = two_windows()
        for plate, reason in ((inclined(),'trim at least one exterior'),
                              (plate_bounding_y(0.),'stay clear'),
                              (plate_bounding_y(2.6),'window crossings'),
                              (polygon_plate(left=-4.92,low=.8),'only one straight edge')):
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError,reason):
                exact_plate_clipped_two_window_sector(wall,plate)
