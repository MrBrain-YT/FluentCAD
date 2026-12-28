"""A real sector boundary keeps the two outer ellipse arcs distinct."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.exact_cylinder_opening_plane_section import (
    exact_cylinder_opening_plane_sections, exact_cylinder_sector_opening_plane_sections,
)
from test_cylinder_opening_plane_section import inclined, window
from test_planar_patch_surface import _brep
from test_round_guide_path_sweep import cylinder
from test_sketch_cylindrical_point_projection import polar
from test_spline_projection_openings import with_openings


def sector(bounds=(0.,3.1), heights=(4.7,7.5), opening=(.1,2.9,5.5,6.3)):
    return with_openings(cylinder(bounds,heights),(opening,))


class CylinderSectorOpeningSectionsTest(TestCase):
    def assert_arcs(self, sections, angles, *, phase=1.5, center=5., amplitude=2., opening=(5.5,6.3), pose=None):
        threshold, tip = (math.acos((height-center)/amplitude) for height in opening)
        expected=((angles[0],phase-threshold),(phase-tip,phase+tip),(phase+threshold,angles[1]))
        for arc,(lo,hi) in zip(sections,expected,strict=True):
            self.assertEqual(arc.edge.geom_type,cad.GeomType.ELLIPSE)
            self.assertFalse(arc.edge.is_closed)
            for u,t in ((lo,0.),(hi,1.)):
                point=polar(5.,u,center+amplitude*math.cos(u-phase))
                if pose is not None:
                    point=cad.Vertex(*point).moved(pose).center()
                self.assertLess((arc.edge.position_at(t)-point).length,2.e-6)

    def test_only_retained_sector_must_clear_axial_rims_and_both_side_owners_remain(self):
        # The underlying full ellipse goes down to z=3, below the wall
        # bottom at 4.7. Only the actual sector has physical material.
        wall,plate=sector(),inclined()
        before=_brep(wall),_brep(plate)
        parts=exact_cylinder_sector_opening_plane_sections(wall,plate)
        self.assertEqual([part.role for part in parts],
                         ['sector-start-to-bottom','top-island','bottom-to-sector-end'])
        self.assert_arcs(parts,(0.,3.1))
        for arc in parts:
            for t in (.12,.5,.88):
                vertex=cad.Vertex(*arc.edge.position_at(t))
                self.assertLess(vertex.distance_to(wall),2.e-6)
                self.assertLess(vertex.distance_to(plate),2.e-6)
        for u in (.42,2.6,4.65):
            absent=cad.Vertex(*polar(5.,u,5.+2.*math.cos(u-1.5)))
            self.assertGreater(min(arc.edge.distance_to(absent) for arc in parts),.28)
        self.assertEqual((_brep(wall),_brep(plate)),before)

    def test_sector_crossing_world_periodicity_and_rigid_pose_do_not_merge_side_arcs(self):
        wall,plate=sector((5.4,8.6),(4.7,7.5),(5.6,8.4,5.5,6.3)),inclined(orientation=7.)
        pose=cad.Pos(11.,-20.,30.)*cad.Rot(24.,-53.,11.)
        wall,plate=wall.moved(pose),plate.moved(pose)
        for a,b in ((wall,plate),(-plate,-wall)):
            parts=exact_cylinder_sector_opening_plane_sections(a,b)
            self.assertEqual([part.role for part in parts],
                             ['sector-start-to-bottom','top-island','bottom-to-sector-end'])
            self.assert_arcs(parts,(5.4,8.6),phase=7.,pose=pose)

    def test_outer_extremum_must_also_stay_inside_not_just_angular_endpoints(self):
        with self.assertRaisesRegex(ValueError,'strictly between the sector rims'):
            exact_cylinder_sector_opening_plane_sections(sector(heights=(4.7,7.)),inclined())
        low=5.+2.*math.cos(3.1-1.5)
        with self.assertRaisesRegex(ValueError,'strictly between the sector rims'):
            exact_cylinder_sector_opening_plane_sections(sector(heights=(low,7.5)),inclined())

    def test_edited_height_changes_arcs_without_changing_named_rims_or_sector_sides(self):
        wall=sector(heights=(4.5,7.5))
        for center in (4.93,5.04):
            with self.subTest(center=center):
                parts=exact_cylinder_sector_opening_plane_sections(wall,inclined(center))
                self.assertEqual([part.role for part in parts],
                                 ['sector-start-to-bottom','top-island','bottom-to-sector-end'])
                self.assert_arcs(parts,(0.,3.1),center=center)

    def test_distinct_periodic_recipe_angular_contacts_and_finite_plate_are_guarded(self):
        with self.assertRaisesRegex(ValueError,'complete cylindrical band'):
            exact_cylinder_opening_plane_sections(sector(),inclined())
        with self.assertRaisesRegex(ValueError,'finite cylindrical sector'):
            exact_cylinder_sector_opening_plane_sections(window(),inclined())
        for wall,plate,reason in (
            (sector(opening=(.18,2.7,5.5,6.3)),inclined(),'two separate transverse'),
            (sector(opening=(.1,2.9,5.5,7.)),inclined(),'two separate transverse'),
            (sector(),inclined(width=9.),'strictly contain'),
        ):
            with self.subTest(reason=reason),self.assertRaisesRegex(ValueError,reason):
                exact_cylinder_sector_opening_plane_sections(wall,plate)
