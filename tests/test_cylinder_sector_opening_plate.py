"""Finite convex plate proofs concern the retained arcs, not the absent ellipse."""
import math
from unittest import TestCase

import build123d as cad

from UI.model.exact_cylinder_opening_plane_section import (
    _prove_convex_plate_covers_ellipse, exact_cylinder_opening_plane_sections,
    exact_cylinder_sector_opening_plane_sections,
)
from UI.model.exact_cylinder_plane_section import _native_ellipse
from UI.model.sketch_cylindrical_opening_point import cylindrical_opening_support
from test_cylinder_opening_plane_section import inclined, window
from test_cylinder_sector_opening_plane_section import sector
from test_planar_patch_surface import _brep


def compact_plate(center=5.):
    sx, sy = .4*math.cos(1.5), .4*math.sin(1.5)
    origin = cad.Vector(0., 0., center)
    frame = cad.Plane(origin=origin, x_dir=(1., 0., sx), z_dir=(-sx, -sy, 1.))
    frame = cad.Plane(origin + frame.y_dir * 2.8, x_dir=frame.x_dir, z_dir=frame.z_dir)
    return cad.Face.make_rect(13., 8., frame)


class CylinderSectorOpeningPlateTest(TestCase):
    def matches(self, actual, baseline, pose=None):
        self.assertEqual([part.role for part in actual], [part.role for part in baseline])
        self.assertEqual(len(actual), 3)
        for result, original in zip(actual, baseline, strict=True):
            self.assertFalse(result.edge.is_closed)
            self.assertEqual(result.edge.geom_type, cad.GeomType.ELLIPSE)
            self.assertAlmostEqual(result.edge.length, original.edge.length, delta=2.e-6)
            for t in (0., .13, .52, .86, 1.):
                goal = original.edge.position_at(t)
                if pose is not None:
                    goal = cad.Vertex(*goal).moved(pose).center()
                self.assertLess((result.edge.position_at(t) - goal).length, 2.e-6)

    def test_compact_plate_excludes_ellipse_material_only_outside_the_physical_sector(self):
        wall = sector()
        finite = compact_plate()
        infinite = inclined()
        outer, *_ = cylindrical_opening_support(wall)
        frame, major, minor, _ = _native_ellipse(outer, finite)
        with self.assertRaisesRegex(ValueError, 'complete section ellipse'):
            _prove_convex_plate_covers_ellipse(finite, frame, major, minor, 2.e-6)
        p = cad.Vertex(0., -5., 5.-2.*math.sin(1.5))
        self.assertLess(p.distance_to(infinite), 2.e-6)
        self.assertGreater(p.distance_to(finite), 2.)
        self.assertGreater(p.distance_to(wall), 3.)
        before = _brep(wall), _brep(finite)
        self.matches(exact_cylinder_sector_opening_plane_sections(wall, finite),
                     exact_cylinder_sector_opening_plane_sections(wall, infinite))
        self.assertEqual((_brep(wall), _brep(finite)), before)

    def test_rotated_patch_retains_the_exact_same_endpoint_owners_after_face_reversal(self):
        wall, plate = sector(heights=(4.55, 7.55)), compact_plate(5.07)
        reference = exact_cylinder_sector_opening_plane_sections(wall, inclined(5.07))
        pose = cad.Pos(71., -53., 31.)*cad.Rot(29., -14., 71.)
        self.matches(exact_cylinder_sector_opening_plane_sections(-plate.moved(pose), -wall.moved(pose)),
                     reference, pose)

    def test_negative_interior_tangent_or_secant_is_not_missed_by_contained_endpoints(self):
        wall = sector()
        outer, *_ = cylindrical_opening_support(wall)
        frame, major, _, _ = _native_ellipse(outer, inclined())
        reference = exact_cylinder_sector_opening_plane_sections(wall, inclined())
        # The major-extremum on the window island is interior to its arc.
        island = reference[1].edge
        tip = max((frame.origin + frame.x_dir * (sign * major) for sign in (-1., 1.)),
                  key=lambda point: point.Y)
        self.assertLess(island.distance_to(cad.Vertex(*tip)), 2.e-6)
        inward_x = frame.x_dir if frame.x_dir.dot(tip-frame.origin) > 0. else -frame.x_dir

        for backoff in (0., .04):
            with self.subTest(backoff=backoff):
                edge_limit = major-backoff
                center = frame.origin+inward_x*((edge_limit-8.)/2.)
                plate = cad.Face.make_rect(edge_limit+8., 20., cad.Plane(center,inward_x,frame.z_dir))
                for item in reference:
                    for t in (0., 1.):
                        self.assertLess(plate.distance_to(cad.Vertex(*item.edge.position_at(t))), 2.e-6)
                with self.assertRaisesRegex(ValueError, 'all three retained sector arcs'):
                    exact_cylinder_sector_opening_plane_sections(wall, plate)

    def test_periodic_two_arc_recipe_does_not_silently_use_sector_plate_proof(self):
        with self.assertRaisesRegex(ValueError, 'complete section ellipse'):
            exact_cylinder_opening_plane_sections(window(), compact_plate())
