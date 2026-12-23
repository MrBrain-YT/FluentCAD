"""Reprojected convex taper retains exact circular and mixed through openings."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import build123d as cad
from OCP.BRepAdaptor import BRepAdaptor_Curve

from UI.model.reprojected_polygon_draft import OpposedPolygonDraft, PolygonDraft, drafted_reference
from UI.model.sketch_redefine_plane import _overlap, redefine_sketch_plane
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_operations import build_extrusion
from test_sketch_redefine_pierced_draft import axial_cap_count, linked_pierced, rectangle_wire
from test_sketch_redefine_polygon_draft import rectangle_volume


def round_wire(plane, x, y, radius):
    return cad.Wire.make_circle(radius, plane=cad.Plane(origin=plane.from_local_coords((x, y, 0.)),
                                                       x_dir=plane.x_dir, z_dir=plane.z_dir))


def mixed_profile(plane):
    return cad.Face(rectangle_wire(plane, 0., 0., 14., 10.),
                    [round_wire(plane, -3., 0., 1.2), rectangle_wire(plane, 3., 0., 2., 3.)])


def circle_cut_volume(depth, angle, radius):
    end = radius + abs(depth) * math.tan(math.radians(angle))
    return math.pi * abs(depth) * (radius ** 2 + radius * end + end ** 2) / 3.


def mixed_volume(height, depth, angle, radius=1.2):
    return (rectangle_volume(14., height, depth, angle)
            - rectangle_volume(2., 3., depth, -angle) - circle_cut_volume(depth, angle, radius))


def assert_circular_cap(test, body, plane, height, radius):
    matches = []
    for face in body.faces():
        if face.geom_type != cad.GeomType.PLANE or len(face.inner_wires()) != 2:
            continue
        if not all(abs(plane.to_local_coords(v.center()).Z - height) < 1.e-7 for v in face.vertices()):
            continue
        for hole in face.inner_wires():
            edges = tuple(hole.edges())
            if len(edges) == 1 and edges[0].is_closed and edges[0].geom_type == cad.GeomType.CIRCLE:
                matches.append(BRepAdaptor_Curve(edges[0].wrapped).Circle())
    native, = matches
    test.assertAlmostEqual(native.Radius(), radius, places=7)
    center = plane.to_local_coords(cad.Vector(*native.Location().Coord()))
    for actual, expected in zip(tuple(center), (-3., 0., height), strict=True):
        test.assertAlmostEqual(actual, expected, places=7)


class RoundOpeningGeometryTest(unittest.TestCase):
    def test_signed_taper_and_axial_direction_keep_native_mixed_caps(self):
        plane = cad.Plane(origin=(8., -3., 18.), x_dir=(1., 0., 0.), z_dir=(0., 1., 2.))
        for depth, angle in ((4., 7.), (-4., 7.), (4., -7.), (-4., -7.)):
            with self.subTest(depth=depth, angle=angle):
                profile = mixed_profile(plane)
                recipe = PolygonDraft(.8, depth, angle)
                result = drafted_reference(profile, plane, recipe)
                actual = build_extrusion(profile, tuple(plane.z_dir), depth, offset=.8, taper=angle).solids()[0]
                self.assertAlmostEqual(result.volume, mixed_volume(10., depth, angle), places=7)
                self.assertAlmostEqual(_overlap(result, actual, 'volume'), result.volume, places=7)
                self.assertEqual(len(result.faces()), 11)
                assert_circular_cap(self, result, plane, .8, 1.2)
                assert_circular_cap(self, result, plane, .8 + depth,
                                    1.2 + abs(depth) * math.tan(math.radians(angle)))

    def test_opposed_draft_with_one_straight_side_retains_an_open_bore(self):
        plane = cad.Plane.XY
        recipe = OpposedPolygonDraft(PolygonDraft(0., 4., 7.), PolygonDraft(0., -3., 0.))
        profile = mixed_profile(plane)
        result = drafted_reference(profile, plane, recipe)
        actual = build_extrusion(profile, (0., 0., 1.), 4., taper=7., second_taper=0.,
                                 second_distance=3., second_extent='distance').solids()[0]
        self.assertAlmostEqual(result.volume, mixed_volume(10., 4., 7.) + mixed_volume(10., 3., 0.))
        self.assertAlmostEqual(_overlap(result, actual, 'volume'), result.volume, places=7)
        assert_circular_cap(self, result, plane, -3., 1.2)
        assert_circular_cap(self, result, plane, 4., 1.2 + 4. * math.tan(math.radians(7.)))
        self.assertEqual(sum(f.geom_type == cad.GeomType.CONE for f in result.faces()), 1)
        self.assertEqual(sum(f.geom_type == cad.GeomType.CYLINDER for f in result.faces()), 1)

    def test_diagonal_circle_polygon_clearance_is_not_a_bounding_box_test(self):
        plane = cad.Plane.XY
        outer = rectangle_wire(plane, 0., 0., 14., 10.)
        inside = [rectangle_wire(plane, 0., 0., 2., 2.), round_wire(plane, 2.5, 2.5, 1.8)]
        profile = cad.Face(outer, inside)
        result = drafted_reference(profile, plane, PolygonDraft(0., 2., 2.))
        self.assertEqual(axial_cap_count(result, plane, 2.), 2)
        self.assertAlmostEqual(result.volume, rectangle_volume(14., 10., 2., 2.)
                               - rectangle_volume(2., 2., 2., -2.) - circle_cut_volume(2., 2., 1.8))
        with self.assertRaisesRegex(ValueError, 'openings would touch'):
            drafted_reference(profile, plane, PolygonDraft(0., 2., 8.))

    def test_three_distinct_round_openings_preserve_centers_and_radii_through_height(self):
        plane = cad.Plane.XY
        circles = ((-3.5, 0., 1.), (0., 0., .9), (3.4, .5, 1.15))
        profile = cad.Face(rectangle_wire(plane, 0., 0., 14., 10.),
                           [round_wire(plane, *values) for values in circles])
        result = drafted_reference(profile, plane, PolygonDraft(0., 4., 7.))
        actual = build_extrusion(profile, (0., 0., 1.), 4., taper=7.).solids()[0]
        self.assertAlmostEqual(result.volume, rectangle_volume(14., 10., 4., 7.)
                               - math.fsum(circle_cut_volume(4., 7., r) for _, _, r in circles))
        self.assertAlmostEqual(_overlap(result, actual, 'volume'), result.volume, places=7)
        for z in (0., 4.):
            self.assertEqual(axial_cap_count(result, plane, z), 3)
        for z in (.3, 2., 3.8):
            slope = z * math.tan(math.radians(7.))
            for x, y, radius in circles:
                self.assertFalse(result.is_inside(cad.Vector(x, y + radius + slope - .03, z)))
                self.assertTrue(result.is_inside(cad.Vector(x, y + radius + slope + .03, z)))

    def test_round_openings_reject_bore_collapse_wall_breakthrough_and_pair_collision(self):
        plane = cad.Plane.XY
        for circles, angle in ((((0., 0., .3),), -7.), (((5.75, 0., 1.),), 7.),
                               (((-1.08, 0., 1.), (1.08, 0., 1.)), 7.)):
            profile = cad.Face(rectangle_wire(plane, 0., 0., 14., 10.),
                               [round_wire(plane, *values) for values in circles])
            with self.subTest(circles=circles), self.assertRaisesRegex(ValueError, 'openings would touch'):
                drafted_reference(profile, plane, PolygonDraft(0., 4., angle))


class RoundOpeningRedefinitionTest(unittest.TestCase):
    def test_linked_tilt_preserves_parametric_bore_and_reopens_as_native_circle(self):
        graph, sketch, target, extrude = linked_pierced(round_opening=True)
        before = graph.to_data()
        review = redefine_sketch_plane(graph, sketch.id, target.id, allow_reorient=True, allow_reproject=True)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(review.graph.feature_step(extrude.id), extrude)
        self.assertEqual(review.graph.body_names[extrude.id], graph.body_names[extrude.id])
        entry, = review.resized_extrusions
        height = 10. * math.cos(math.radians(32.))
        self.assertAlmostEqual(entry.old_volume, mixed_volume(10., 4., 7.))
        self.assertAlmostEqual(entry.new_volume, mixed_volume(height, 4., 7.))
        assert_circular_cap(self, review.graph.latest_solid, review.graph.results[target.id], .8, 1.2)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'Mixed native bore draft.fcad')
            save_snapshot(file, review.graph.latest_solid, [], [], feature_graph=review.graph)
            reopened = load_snapshot(file, include_feature_graph=True)[-1]
            reopened.set_parameters({**reopened.parameters, 'bore': '1.4 mm'})
            self.assertAlmostEqual(reopened.latest_solid.volume, mixed_volume(height, 4., 7., 1.4))
            assert_circular_cap(self, reopened.latest_solid, reopened.results[target.id], .8, 1.4)
