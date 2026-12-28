"""True finite-plate endpoints on native windowed sector intersections."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.exact_cylinder_sector_plate_clipped import exact_plate_clipped_sector_window
from UI.model.exact_cylinder_opening_plane_section import exact_cylinder_sector_opening_plane_sections
from test_cylinder_opening_plane_section import inclined, window
from test_cylinder_sector_opening_plane_section import sector
from test_planar_patch_surface import _brep
from test_sketch_cylindrical_point_projection import polar


def plate_bounding_y(lower, upper=8., *, xwidth=18., center=5., phase=1.5):
    # Build a plane with its exact intersection with a specified world Y
    # as a straight boundary. Its local X follows increasing world X.
    x_slope,y_slope = .4*math.cos(phase),.4*math.sin(phase)
    normal = cad.Vector(-x_slope,-y_slope,1.)
    along = cad.Vector(1.,0.,x_slope).normalized()
    across = normal.cross(along).normalized()
    midpoint = (lower+upper)*.5
    support = cad.Plane(origin=(0.,midpoint,center+y_slope*midpoint),x_dir=along,z_dir=normal)
    return cad.Face.make_rect(xwidth,(upper-lower)/across.Y,support)


def world(u, *, phase=1.5, center=5.):
    return polar(5.,u,center+2.*math.cos(u-phase))


class CylinderSectorPlateClippedTest(TestCase):
    def assert_geometry(self, parts, expected, plate, pose=None):
        self.assertEqual(len(parts),3)
        for part,(start,end,owner) in zip(parts,expected,strict=True):
            self.assertEqual(part.edge.geom_type,cad.GeomType.ELLIPSE)
            self.assertFalse(part.edge.is_closed)
            a,b=(tuple(p) if pose is None else tuple(cad.Vertex(*p).moved(pose).center()) for p in (start,end))
            self.assertLess((part.edge.position_at(0.)-cad.Vector(*a)).length,2.e-6)
            self.assertLess((part.edge.position_at(1.)-cad.Vector(*b)).length,2.e-6)
            self.assertEqual(part.clipped_end,owner)
            if owner is None:
                self.assertIsNone(part.plate_edge)
            else:
                self.assertEqual(sum(side.is_same(part.plate_edge) for side in plate.edges()),1)
                point = a if owner=='start' else b
                self.assertLess(part.plate_edge.distance_to(cad.Vertex(*point)),2.e-6)

    def test_two_true_plate_endpoints_can_share_one_actual_boundary(self):
        wall,plate = sector(),plate_bounding_y(.8)
        baseline = (_brep(wall),_brep(plate))
        first = math.asin(.8/5.)
        rim = math.acos(.5/2.)
        mid = math.acos(1.3/2.)
        expected = ((world(first),world(1.5-rim),'start'),
                    (world(1.5-mid),world(1.5+mid),None),
                    (world(1.5+rim),world(math.pi-first),'end'))
        parts = exact_plate_clipped_sector_window(wall,plate)
        self.assert_geometry(parts,expected,plate)
        self.assertTrue(parts[0].plate_edge.is_same(parts[2].plate_edge))
        self.assertEqual([p.role for p in parts],
                         ['sector-start-to-bottom','top-island','bottom-to-sector-end'])
        self.assertEqual((_brep(wall),_brep(plate)),baseline)
        with self.assertRaisesRegex(ValueError,'strictly contain all three'):
            exact_cylinder_sector_opening_plane_sections(wall,plate)

    def test_one_end_keeps_sector_ownership_and_the_other_is_cut(self):
        # The end of the actual sector is y≈0.208. A plate at y=.12 cuts
        # only the start. The opposite endpoint remains the native side.
        wall,plate = sector(),plate_bounding_y(.12)
        parts = exact_plate_clipped_sector_window(wall,plate)
        original = exact_cylinder_sector_opening_plane_sections(wall,inclined())
        for part,old in zip(parts[1:],original[1:],strict=True):
            self.assertIsNone(part.plate_edge)
            for station in (0.,.26,.61,1.):
                self.assertLess((part.edge.position_at(station)-old.edge.position_at(station)).length,2.e-6)
        self.assertEqual(parts[0].clipped_end,'start')
        self.assertLess((parts[0].edge.position_at(0.)-world(math.asin(.12/5.))).length,2.e-6)

    def test_rigid_pose_and_operand_reversal_keep_native_endpoint_and_edge_ownership(self):
        wall,plate = sector(),plate_bounding_y(.68)
        expected = [(part.edge.position_at(0.),part.edge.position_at(1.),part.clipped_end)
                    for part in exact_plate_clipped_sector_window(wall,plate)]
        pose = cad.Pos(19.,-32.,27.)*cad.Rot(23.,-38.,61.)
        posed_plate = -plate.moved(pose)
        parts = exact_plate_clipped_sector_window(posed_plate,-wall.moved(pose))
        self.assert_geometry(parts,expected,posed_plate,pose)

    def test_full_coverage_periodic_and_plate_that_removes_window_crossing_are_distinct(self):
        with self.assertRaisesRegex(ValueError,'trim at least one'):
            exact_plate_clipped_sector_window(sector(),inclined())
        with self.assertRaisesRegex(ValueError,'not a full band'):
            exact_plate_clipped_sector_window(window(),plate_bounding_y(.8))
        with self.assertRaisesRegex(ValueError,'window crossings and the middle'):
            exact_plate_clipped_sector_window(sector(),plate_bounding_y(1.7))
        with self.assertRaisesRegex(ValueError,'stay clear'):
            exact_plate_clipped_sector_window(sector(),plate_bounding_y(0.))

    def test_boundary_corner_competition_and_internal_hole_fail_closed(self):
        solid_plate = plate_bounding_y(.8)
        x_axis = cad.Vector(1.,0.,.4*math.cos(1.5)).normalized()
        y_cross = math.asin(.8/5.)
        rim_cross = 1.5-math.acos(.5/2.)
        x_cut = sum((world(u)-solid_plate.center()).dot(x_axis) for u in (y_cross,rim_cross))*.5
        with self.assertRaisesRegex(ValueError,'only one straight edge|corner cannot'):
            exact_plate_clipped_sector_window(sector(),plate_bounding_y(.8,xwidth=2.*x_cut))
        p = cad.Plane(origin=solid_plate.center(),z_dir=solid_plate.normal_at())
        hole = cad.Wire.make_circle(.2,p)
        pierced = cad.Face(solid_plate.outer_wire(),[hole])
        with self.assertRaisesRegex(ValueError,'polygon without holes'):
            exact_plate_clipped_sector_window(sector(),pierced)
