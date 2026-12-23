"""Finite CAD sections, stable spatial links and the ViewCube review controls."""

from copy import deepcopy
from itertools import permutations
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
import numpy as np
from OCP.BRep import BRep_Tool
from PySide6 import QtCore, QtTest, QtWidgets

import test_independent_sketch_projection as owner_fixture
import test_sketch_scene_constraints as viewport_fixture

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.project_to_surface import (
    FACE_PAIR_GROUP, SKETCH_PAIR_GROUP, make_face_pair_intersection, make_sketch_curve_intersection,
    make_surface_projection, named_surface_projection_curves,
    same_surface_projection, validate_surface_projection,
)
from UI.model.sketch_intersection_groups import (
    NESTED_CONIC_SECTION_ARCHIVE, NESTED_NATIVE_SECTION_ARCHIVE, group_section_pieces,
    section_topology_record, validate_section_topology,
    verify_cached_section,
)
from UI.model.sketch_links import LinkedSketchGeometry, freeze_sketch_geometry, make_sketch_link, restore_sketch_geometry
from UI.model.sketch_lost_projections import detach_sketch_links, lost_projections, relink_lost_projection
from UI.model.sketch_surface_intersections import (
    intersect_sketch_curtain, intersect_sketch_curtain_pieces, intersect_trimmed_faces, intersect_two_sketch_curves,
)
from UI.model.sketch_projection_curves import projectable_sketch_curves
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.surface_body import PATCH_KIND


def assert_point(actual, expected, tolerance=2e-6):
    np.testing.assert_allclose(tuple(actual), tuple(expected), atol=tolerance, rtol=0.)


def edge_positions(edge):
    return [tuple(edge.position_at(t)) for t in (0., .2, .5, .8, 1.)]


def assert_same_named_geometry(before, after):
    assert [name for name, _ in before] == [name for name, _ in after]
    for (_, a), (_, b) in zip(before, after):
        assert a.geom_type == b.geom_type
        np.testing.assert_allclose(edge_positions(a), edge_positions(b), atol=2e-6, rtol=0.)


def cap_with_slot():
    return cad.Face(cad.Wire.make_rect(18, 12), [cad.Wire.make_rect(2, 8)])


def local_circle():
    return cad.Edge.make_circle(3., cad.Plane((0, 0, 5)))


def side_of(shape, kind):
    return next(face for face in shape.faces() if face.geom_type == kind)


def round_support(kind, dimensions, position=(0, 0, 0)):
    return Feature.create(kind.title(), 'primitive', {
        'type': kind, 'dimensions': dimensions, 'position': list(position)})


def face_pair_graph():
    plate = round_support('box', [26, 8, 12], (0, 4, 0))
    roller = round_support('cylinder', [5, 16], (0, 'shift', 0))
    stand_in = round_support('cylinder', [5, 16], (0, -2, 0))
    plane = Feature.create('Drawing plane', 'datum_plane', {})
    destination = Feature.create('Spatial section', 'planar_sketch', {'entities': []}, plane.id)
    return FeatureGraph([plate, roller, stand_in, plane, destination], {'shift': 1.}), plate, roller, stand_in, destination


def selections(graph, first, second):
    a, b = graph.results[first.id], graph.results[second.id]
    i = min(range(len(a.faces())), key=lambda fi: a.faces()[fi].center().Y)
    j = next(fi for fi, face in enumerate(b.faces()) if face.geom_type == cad.GeomType.CYLINDER)
    return a, b, i, j


def make_pair(graph, first, second, *, link_id=None, swap=False):
    a, b, i, j = selections(graph, first, second)
    args = (first.id, a, graph.body_names[first.id], i)
    args2 = (second.id, b, graph.body_names[second.id], j)
    return make_face_pair_intersection(*(args2 + args if swap else args + args2), link_id=link_id)


def nested_face_pair_graph():
    plate = round_support('box', [30., 30., 1.], (0., 0., 'plate_z'))
    ring = Feature.create('Torus', 'frozen_body', {'brep': encode_body(cad.Solid.make_torus(6., 2.))})
    plane = Feature.create('Drawing plane', 'datum_plane', {})
    destination = Feature.create('Nested section', 'planar_sketch', {'entities': []}, plane.id)
    return FeatureGraph([plate, ring, plane, destination], {'plate_z': -.5}), plate, ring, destination


def make_nested_pair(graph, plate, ring, *, link_id=None):
    a, b = graph.results[plate.id], graph.results[ring.id]
    i = max(range(len(a.faces())), key=lambda index: a.faces()[index].center().Z)
    j = next(index for index, face in enumerate(b.faces()) if face.geom_type == cad.GeomType.TORUS)
    return ((i, j), make_face_pair_intersection(
        plate.id, a, graph.body_names[plate.id], i, ring.id, b, graph.body_names[ring.id], j, link_id=link_id))


def tilted_native_pair_graph():
    ring = Feature.create('Torus', 'frozen_body', {'brep': encode_body(cad.Solid.make_torus(10., 3.))})
    support = Feature.create('Tilted cross section', 'datum_plane', {
        'origin': [0., 0., 'height'], 'normal': [.08, 0., 1.]})
    profile = Feature.create('Section plate outline', 'planar_sketch', {
        'points': {'a': [-18., -18.], 'b': [18., -18.], 'c': [18., 18.], 'd': [-18., 18.]},
        'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}]}, support.id)
    graph = FeatureGraph([ring, support, profile], {'height': .15})
    sheet = Feature.create('Finite tilted surface', PATCH_KIND,
                           {'profile_key': graph.results[profile.id].profile_keys[0]}, profile.id)
    drawing = Feature.create('Section sketch frame', 'datum_plane', {})
    dst = Feature.create('Nested spline cross section', 'planar_sketch', {'entities': []}, drawing.id)
    return graph.inserting(len(graph.features), [sheet, drawing, dst]), sheet, ring, dst


def planar_source_graph():
    plane = Feature.create('Top sketch plane', 'datum_plane', {'origin': [0, 0, 4]})
    circle = Feature.create('Guide', 'planar_sketch', {
        'entities': [{'type': 'circle', 'center': 'c', 'radius': 'radius'}], 'points': {'c': [0, 0]}}, plane.id)
    block = round_support('box', [18, 12, 4])
    slot = Feature.create('Slot', 'primitive', {
        'type': 'box', 'operation': 'cut', 'dimensions': ['slot', 8, 8]}, block.id)
    destination = Feature.create('Section', 'planar_sketch', {'entities': []}, plane.id)
    return FeatureGraph([plane, circle, block, slot, destination], {'radius': 3., 'slot': 2.}), circle, slot, destination


def make_clipped(graph, source, support, *, link_id=None):
    a = graph.results[source.id]
    b = graph.results[support.id]
    face = max(range(len(b.faces())), key=lambda i: b.faces()[i].center().Z)
    key, _ = named_surface_projection_curves(a)[0]
    return make_surface_projection(source.id, a, key, support.id, b, face, graph.body_names[support.id],
                                   intersection=True, all_pieces=True, link_id=link_id)


def two_sketch_graph():
    stock = round_support('box', [2, 2, 2])
    xy = Feature.create('XY', 'datum_plane', {})
    xz = Feature.create('XZ', 'datum_plane', {'normal': [0, -1, 0], 'x_dir': [1, 0, 0]})
    a = Feature.create('Source circle', 'planar_sketch', {
        'entities': [{'type': 'circle', 'center': 'c', 'radius': 4.}], 'points': {'c': [0, 0]}}, xy.id)
    b = Feature.create('Tilted source line', 'planar_sketch', {
        'entities': [{'type': 'line', 'points': ['a', 'b']}],
        'points': {'a': [-3, 'height'], 'b': [2, 'height']}}, xz.id)
    d = Feature.create('Spatial sketch', 'planar_sketch', {'entities': []}, xy.id)
    return FeatureGraph([stock, xy, xz, a, b, d], {'height': 2.}), a, b, d


def pair_from_sketches(graph, a, b, **kwargs):
    left, right = graph.results[a.id], graph.results[b.id]
    first = named_surface_projection_curves(left)[0][0]
    second = named_surface_projection_curves(right)[0][0]
    return make_sketch_curve_intersection(a.id, left, first, b.id, right, second, all_pieces=True, **kwargs)


class SectionGroupGeometryTest(unittest.TestCase):
    def test_tilted_torus_returns_two_strictly_nested_native_loops_independent_of_kernel_order(self):
        ring = side_of(cad.Solid.make_torus(10., 3.), cad.GeomType.TORUS)
        plane = cad.Plane(origin=(0., 0., .15), z_dir=(.08, 0., 1.))
        plate = cad.Face.make_rect(35., 35., plane)
        sections = intersect_trimmed_faces(plate, ring)
        self.assertEqual(len(sections), 4)
        group = group_section_pieces(sections, cad.Plane.XY, allow_nested_loops=True)
        self.assertTrue(group.nested and group.native_planar)
        self.assertEqual(group.topology, ((True, ('BSPLINE',) * 3), (True, ('BSPLINE',))))
        self.assertGreater(sum(edge.length for _, edge in group.edges[:3]), group.edges[-1][1].length)
        for perm in permutations(sections):
            same = group_section_pieces(perm, cad.Plane.XY, allow_nested_loops=True)
            assert_same_named_geometry(group.edges, same.edges)
        for _, curve in group.edges:
            for t in (0., .19, .45, .8, 1.):
                point = curve.position_at(t)
                self.assertAlmostEqual((point - plane.origin).dot(plane.z_dir), 0., places=6)
                self.assertLess(ring.distance_to(cad.Vertex(*point)), 2.e-6)

    def test_nested_planar_branch_certificate_rejects_nonplanar_and_tangent_entries(self):
        outer = cad.Wire.make_polygon([(-6., -6.), (6., -6.), (6., 6.), (-6., 6.)], close=True)
        inner = cad.Edge.make_ellipse(2., 1.)
        lines = list(outer.edges())
        grouped = group_section_pieces([*lines, inner], cad.Plane.XY, allow_nested_loops=True)
        self.assertTrue(grouped.native_planar)
        self.assertEqual(grouped.topology, ((True, ('LINE',) * 4), (True, ('ELLIPSE',))))
        recipe = section_topology_record(grouped.topology, nested=True, native_planar=True)
        broken = deepcopy(recipe)
        broken[1]['native_planar_loop'] = False
        with self.assertRaisesRegex(ValueError, 'nesting order'):
            validate_section_topology(broken)
        tangent = inner.translate((4., 0., 0.))
        with self.assertRaises(ValueError):
            group_section_pieces([*lines, tangent], cad.Plane.XY, allow_nested_loops=True)
        not_coplanar = inner.rotate(cad.Axis.X, 19.)
        with self.assertRaisesRegex(ValueError, 'cannot be distinguished'):
            group_section_pieces([*lines, not_coplanar], cad.Plane.XY, allow_nested_loops=True)

    def test_strictly_nested_complete_conics_use_native_containment_not_local_axes(self):
        outer = cad.Edge.make_ellipse(8., 6.)
        middle = cad.Edge.make_circle(3., cad.Plane(origin=(1., .4, 0.)))
        inner = cad.Edge.make_ellipse(1.2, .8, cad.Plane(origin=(.5, .25, 0.), x_dir=(1., 1., 0.)))
        expected = [cad.GeomType.ELLIPSE, cad.GeomType.CIRCLE, cad.GeomType.ELLIPSE]
        for order in permutations((outer, middle, inner)):
            for plane in (cad.Plane.XY, cad.Plane(origin=(3., -2., 4.), z_dir=(1., 2., 3.))):
                group = group_section_pieces(order, plane, allow_nested_loops=True)
                self.assertTrue(group.nested)
                self.assertEqual([edge.geom_type for _, edge in group.edges], expected)
                self.assertTrue(all(named[1] is source for named, source in zip(group.edges, (outer, middle, inner))))
                rows = section_topology_record(group.topology, nested=True)
                self.assertEqual([row['nesting_depth'] for row in rows], [0, 1, 2])
                validate_section_topology(rows)
        with self.assertRaisesRegex(ValueError, 'cannot be distinguished'):
            group_section_pieces((outer, middle, inner), cad.Plane.XY)

    def test_nested_order_refuses_kissing_or_unordered_discs_and_different_planes(self):
        first = cad.Edge.make_circle(1.)
        for other in (cad.Edge.make_circle(1., cad.Plane(origin=(1.6, 1.6, 0.))),
                      cad.Edge.make_circle(.5, cad.Plane(origin=(.5, 0., 0.)))):
            with self.subTest(other=other.center()), self.assertRaises(ValueError):
                group_section_pieces((first, other), cad.Plane.XY, allow_nested_loops=True)
        other = cad.Edge.make_circle(.5, cad.Plane(origin=(0., 0., 1.)))
        regular = group_section_pieces((other, first), cad.Plane.XY, allow_nested_loops=True)
        self.assertFalse(regular.nested)
        self.assertEqual([edge.center().Z for _, edge in regular.edges], [0., 1.])

    def test_hole_clips_circle_and_keeps_native_seam_parts(self):
        face, source = cap_with_slot(), local_circle()
        with self.assertRaisesRegex(ValueError, 'exactly one connected curve'):
            intersect_sketch_curtain(source, (0, 0, 1), face)
        pieces = intersect_sketch_curtain_pieces(source, (0, 0, 1), face)
        group = group_section_pieces(pieces, cad.Plane.XY)
        self.assertEqual(len(group.topology), 2)
        self.assertEqual(len(group.edges), 3)
        self.assertFalse(any(closed for closed, _ in group.topology))
        expected = 3. * (2 * math.pi - 4 * math.asin(1 / 3.))
        self.assertAlmostEqual(sum(edge.length for _, edge in group.edges), expected, places=7)
        for _, piece in group.edges:
            self.assertEqual(piece.geom_type, cad.GeomType.CIRCLE)
            self.assertAlmostEqual(piece.radius, 3.)
            for x, y, z in edge_positions(piece):
                self.assertGreaterEqual(abs(x), 1. - 2e-6)
                self.assertAlmostEqual(z, 0.)
                self.assertAlmostEqual(x * x + y * y, 9.)

    def test_every_permutation_gets_same_directed_names(self):
        pieces = intersect_sketch_curtain_pieces(local_circle(), (0, 0, 1), cap_with_slot())
        canonical = group_section_pieces(pieces, cad.Plane.XY)
        for order in permutations(pieces):
            grouped = group_section_pieces(order, cad.Plane.XY)
            self.assertEqual(grouped.topology, canonical.topology)
            assert_same_named_geometry(canonical.edges, grouped.edges)

    def test_reversing_source_reverses_line_and_seam_chain_without_moving_them(self):
        source = local_circle()
        face = cap_with_slot()
        normal = (0, 0, 1)
        a = group_section_pieces(intersect_sketch_curtain_pieces(source, normal, face), cad.Plane.XY)
        b = group_section_pieces(intersect_sketch_curtain_pieces(source.reversed(), normal, face), cad.Plane.XY)
        a0, a1, a2 = (edge for _, edge in a.edges)
        b0, b1, b2 = (edge for _, edge in b.edges)
        for forward, reverse in ((a0, b0), (a1, b2), (a2, b1)):
            assert_point(forward.position_at(0.), reverse.position_at(1.))
            assert_point(forward.position_at(1.), reverse.position_at(0.))

    def test_unclipped_circle_remains_one_closed_analytic_edge(self):
        source = local_circle()
        result, = intersect_sketch_curtain_pieces(source, (0, 0, 1), cad.Face.make_rect(8, 8))
        group = group_section_pieces((result,), cad.Plane.XY)
        self.assertEqual(group.topology, ((True, ('CIRCLE',)),))
        self.assertAlmostEqual(result.length, 6 * math.pi)
        self.assertEqual(result.geom_type, cad.GeomType.CIRCLE)

    def test_left_and_right_cylinder_generators_are_both_preserved(self):
        cylinder = side_of(cad.Cylinder(5, 12), cad.GeomType.CYLINDER)
        line = cad.Edge.make_line((-2, 0, -9), (-2, 0, 9))
        # Orient the extruded sheet normal so the line at y=0 spans the
        # complete cylinder in x, but not beyond the cylinder's end caps.
        results = intersect_sketch_curtain_pieces(line, (1, 0, 0), cylinder)
        self.assertEqual(len(results), 2)
        for edge in results:
            self.assertEqual(edge.geom_type, cad.GeomType.LINE)
            a, b = edge.position_at(0.), edge.position_at(1.)
            self.assertAlmostEqual(a.X, b.X)
            self.assertAlmostEqual(abs(a.X), 5.)
            self.assertAlmostEqual(a.Y, 0.)
            self.assertAlmostEqual(a.Z, -6.)
            self.assertAlmostEqual(b.Z, 6.)

    def test_transverse_sphere_sphere_is_one_closed_chain_of_native_arcs(self):
        f = side_of(cad.Sphere(5), cad.GeomType.SPHERE)
        g = side_of(cad.Sphere(5).moved(cad.Pos(3, 0, 0)), cad.GeomType.SPHERE)
        pieces = intersect_trimmed_faces(f, g)
        section = group_section_pieces(pieces, cad.Plane.XY)
        self.assertEqual(section.topology, ((True, ('CIRCLE', 'CIRCLE')),))
        self.assertAlmostEqual(sum(p.length for p in pieces), 2 * math.pi * math.sqrt(25 - 2.25))
        for _, edge in section.edges:
            self.assertLessEqual(BRep_Tool.Tolerance_s(edge.wrapped), 2e-6)
            for x, y, z in edge_positions(edge):
                self.assertAlmostEqual(x, 1.5)
                self.assertAlmostEqual(y * y + z * z, 22.75)

    def test_tilted_plane_and_cylinder_yield_an_exact_ellipse_on_both(self):
        plane = cad.Plane(origin=(0., 0., 1.), x_dir=(1, 0, 0), z_dir=(0, .35, 1))
        flat = cad.Face.make_rect(24, 24, plane)
        body = side_of(cad.Cylinder(4, 14), cad.GeomType.CYLINDER)
        edges = intersect_trimmed_faces(flat, body)
        section = group_section_pieces(edges, cad.Plane.XY)
        self.assertEqual(len(section.topology), 1)
        self.assertTrue(section.topology[0][0])
        for _, edge in section.edges:
            self.assertEqual(edge.geom_type, cad.GeomType.ELLIPSE)
            for x, y, z in edge_positions(edge):
                self.assertAlmostEqual(x*x + y*y, 16., delta=2e-6)
                self.assertAlmostEqual(z + .35*y, 1., delta=2e-6)

    def test_planar_face_pair_respects_both_outer_boundaries_and_hole(self):
        first = cap_with_slot()
        second = cad.Face.make_rect(9, 8, cad.Plane(origin=(.5, 0, 0), x_dir=(1, 0, 0), z_dir=(0, 1, 0)))
        pieces = intersect_trimmed_faces(first, second)
        section = group_section_pieces(pieces, cad.Plane.XY)
        bounds = [sorted([edge.position_at(0.).X, edge.position_at(1.).X]) for _, edge in section.edges]
        np.testing.assert_allclose(bounds, [[-4., -1.], [1., 5.]], atol=2e-6, rtol=0.)
        self.assertEqual([edge.geom_type for edge in pieces], [cad.GeomType.LINE] * 2)

    def test_parallel_coincident_and_disjoint_supports_are_not_sections(self):
        first = cad.Face.make_rect(8, 8)
        for second in (first, cad.Face.make_rect(6, 6),
                       cad.Face.make_rect(8, 8, cad.Plane((0, 0, 1))),
                       cad.Face.make_rect(8, 8, cad.Plane((9, 0, 0), z_dir=(1, 0, 0)))):
            with self.subTest(second=second), self.assertRaises(ValueError):
                intersect_trimmed_faces(first, second)

    def test_sphere_tangency_does_not_create_a_curve(self):
        a = side_of(cad.Sphere(5), cad.GeomType.SPHERE)
        b = side_of(cad.Sphere(5).moved(cad.Pos(10, 0, 0)), cad.GeomType.SPHERE)
        with self.assertRaises(ValueError):
            intersect_trimmed_faces(a, b)

    def test_three_way_junction_is_not_reported_as_simple_chain(self):
        pieces = [cad.Edge.make_line(a, b) for a, b in [
            ((-2, 0, 0), (0, 0, 0)), ((0, 0, 0), (2, 0, 0)), ((0, 0, 0), (0, 2, 0)),
        ]]
        with self.assertRaisesRegex(ValueError, 'Branching'):
            group_section_pieces(pieces, cad.Plane.XY)

    def test_native_interior_crossing_is_rejected_without_using_pick_samples(self):
        a = cad.Edge.make_line((-7, 0, 0), (6, 0, 0))
        b = cad.Edge.make_line((.227, -5, 0), (.227, 7, 0))
        with self.assertRaisesRegex(ValueError, 'cross away'):
            group_section_pieces([a, b], cad.Plane.XY)

    def test_disconnected_curves_with_overlapping_bounding_boxes_are_not_ordered_by_occ(self):
        a = cad.Edge.make_line((-2, -2, 0), (1, 1, 0))
        b = cad.Edge.make_line((-1, -2, 0), (2, 1, 0))
        with self.assertRaisesRegex(ValueError, 'cannot be distinguished'):
            group_section_pieces([a, b], cad.Plane.XY)

    def test_geometry_and_recipe_edge_limits_are_independent(self):
        pieces = [cad.Edge.make_line((i * 3, 0, 0), (i * 3 + 1, 0, 0)) for i in range(17)]
        with self.assertRaisesRegex(ValueError, 'between 1 and 16'):
            group_section_pieces(pieces, cad.Plane.XY)
        validate_section_topology([{'closed': False, 'types': ['LINE']}] * 16)
        with self.assertRaisesRegex(ValueError, 'Invalid'):
            validate_section_topology([{'closed': False, 'types': ['LINE']}] * 17)
        with self.assertRaisesRegex(ValueError, 'Invalid'):
            validate_section_topology([{'closed': False, 'types': ['LINE'] * 9}] * 2)


class LinkedSectionTest(unittest.TestCase):
    def test_tilted_native_loop_link_reopens_preserves_names_and_recovers_after_lost_section(self):
        graph, sheet, torus, dst = tilted_native_pair_graph()
        side = next(i for i, f in enumerate(graph.results[torus.id].faces()) if f.geom_type == cad.GeomType.TORUS)
        link, geometry = make_face_pair_intersection(sheet.id, graph.results[sheet.id], None, 0,
                                    torus.id, graph.results[torus.id], graph.body_names[torus.id], side)
        self.assertEqual(link['section_topology'], [
            {'closed': True, 'types': ['BSPLINE'] * 3, 'nesting_depth': 0, 'native_planar_loop': True},
            {'closed': True, 'types': ['BSPLINE'], 'nesting_depth': 1, 'native_planar_loop': True},
        ])
        verify_cached_section(link, geometry)
        graph.edit(dst.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as loc:
            file = Path(loc, 'native-loops.fcad')
            old = Path(loc, 'old-projection.fcad')
            save_snapshot(file, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(file) as archive, zipfile.ZipFile(old, 'w') as downgrade:
                manifest = json.loads(archive.read('manifest.json'))
                self.assertEqual(manifest['version'], NESTED_NATIVE_SECTION_ARCHIVE)
                manifest['version'] = NESTED_CONIC_SECTION_ARCHIVE
                for member in archive.namelist():
                    downgrade.writestr(member, json.dumps(manifest) if member == 'manifest.json' else archive.read(member))
            with self.assertRaises(ValueError):
                load_snapshot(old)
            graph = load_snapshot(file, include_feature_graph=True)[-1]
        assert_same_named_geometry(geometry.edges, graph.results[dst.id].linked_edges)
        graph.set_parameters({'height': .24})
        self.assertFalse(lost_projections(graph, dst.id))
        altered = graph.results[dst.id].linked_edges
        self.assertEqual([name for name, _ in altered], [name for name, _ in geometry.edges])
        self.assertNotEqual(edge_positions(altered[0][1]), edge_positions(geometry.edges[0][1]))
        graph.set_parameters({'height': 9.})
        self.assertEqual([row.identifier for row in lost_projections(graph, dst.id)], [link['id']])
        assert_same_named_geometry(altered, graph.results[dst.id].linked_edges)
        graph.set_parameters({'height': .15})
        self.assertFalse(lost_projections(graph, dst.id))
        assert_same_named_geometry(geometry.edges, graph.results[dst.id].linked_edges)

    def test_plane_sections_of_torus_pin_two_nested_loops_through_motion_and_archive(self):
        graph, plate, ring, dst = nested_face_pair_graph()
        _, (link, geometry) = make_nested_pair(graph, plate, ring)
        self.assertEqual(link['section_topology'], [
            {'closed': True, 'types': ['CIRCLE'], 'nesting_depth': 0},
            {'closed': True, 'types': ['CIRCLE'], 'nesting_depth': 1},
        ])
        self.assertEqual([edge.radius for _, edge in geometry.edges], [8., 4.])
        names = [name for name, _ in geometry.edges]
        self.assertEqual(names, [f"{link['id']}:section:1:1", f"{link['id']}:section:2:1"])
        spoof = LinkedSketchGeometry(tuple((name, geometry.edges[1 - i][1]) for i, name in enumerate(names)),
                                    (), spatial=True)
        with self.assertRaisesRegex(ValueError, 'outer-to-inner'):
            verify_cached_section(link, spoof)
        for depth in (False, 1, 3):
            bad = deepcopy(link)
            bad['section_topology'][0]['nesting_depth'] = depth
            with self.assertRaisesRegex(ValueError, 'nesting order'):
                validate_surface_projection(bad)
        graph.edit(dst.id, parameters={'entities': [], 'links': [link]})
        self.assertEqual(feature_dependencies(graph.features[-1]), {plate.id, ring.id, dst.input_id})
        graph.set_parameters({'plate_z': .5})
        self.assertFalse(lost_projections(graph, dst.id))
        altered = graph.results[dst.id].linked_edges
        self.assertEqual([name for name, _ in altered], names)
        for (_, edge), radius in zip(altered, (6. + math.sqrt(3.), 6. - math.sqrt(3.))):
            self.assertAlmostEqual(edge.radius, radius)
            self.assertAlmostEqual(edge.center().Z, 1.)

        with TemporaryDirectory() as loc:
            path = Path(loc, 'nested.fcad')
            old = Path(loc, 'pre-nesting.fcad')
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(path) as src:
                manifest = json.loads(src.read('manifest.json'))
                self.assertEqual(manifest['version'], NESTED_CONIC_SECTION_ARCHIVE)
                manifest['version'] = 261
                with zipfile.ZipFile(old, 'w') as legacy:
                    for member in src.namelist():
                        legacy.writestr(member, json.dumps(manifest) if member == 'manifest.json' else src.read(member))
            with self.assertRaisesRegex(ValueError, 'surface projection archive'):
                load_snapshot(old)
            graph = load_snapshot(path, include_feature_graph=True)[-1]
        assert_same_named_geometry(altered, graph.results[dst.id].linked_edges)
        graph.set_parameters({'plate_z': 1.5})
        row, = lost_projections(graph, dst.id)
        self.assertEqual(row.identifier, link['id'])
        assert_same_named_geometry(altered, graph.results[dst.id].linked_edges)
        graph.set_parameters({'plate_z': -.5})
        self.assertFalse(lost_projections(graph, dst.id))
        assert_same_named_geometry(geometry.edges, graph.results[dst.id].linked_edges)

    def test_face_pair_pins_two_trimmed_face_identities_and_detects_reverse_duplicate(self):
        graph, first, second, _, _ = face_pair_graph()
        link, geometry = make_pair(graph, first, second)
        reverse, flipped = make_pair(graph, first, second, swap=True)
        self.assertEqual(link['direction_mode'], FACE_PAIR_GROUP)
        self.assertEqual(link['source_face']['body_id'], graph.body_names[first.id][0])
        self.assertEqual(link['target_face']['body_id'], graph.body_names[second.id][0])
        self.assertTrue(same_surface_projection(reverse, link))
        for ref in (link['source_face'], link['target_face']):
            self.assertEqual(ref['version'], 3)
            self.assertIs(ref['body_frame'], True)
            self.assertIs(ref['track_survivors'], False)
        self.assertEqual(len(geometry.edges), 2)
        self.assertEqual(len(flipped.edges), 2)
        self.assertTrue(geometry.spatial)

    def test_face_pair_tracks_both_inputs_and_declares_dependencies_on_each(self):
        graph, first, second, _, dst = face_pair_graph()
        link, geometry = make_pair(graph, first, second)
        graph.edit(dst.id, parameters={'entities': [], 'links': [link]})
        feature = graph.features[-1]
        self.assertEqual(feature_dependencies(feature), {first.id, second.id, dst.input_id})
        for item in (first, second):
            self.assertEqual([step.id for step in graph.deletion_order(item.id)], [item.id, dst.id])
        graph.set_parameters({'shift': 2.})
        result = graph.results[dst.id]
        self.assertFalse(graph.link_issues)
        self.assertEqual([name for name, _ in geometry.edges], [name for name, _ in result.linked_edges])
        for _, edge in result.linked_edges:
            self.assertAlmostEqual(abs(edge.position_at(.5).X), math.sqrt(21))
            self.assertAlmostEqual(edge.length, 12.)
        graph.edit(first.id, parameters={**first.parameters, 'position': [0, 5, 0]})
        self.assertFalse(graph.link_issues)
        for _, edge in graph.results[dst.id].linked_edges:
            self.assertAlmostEqual(edge.position_at(.5).Y, 1.)
            self.assertAlmostEqual(abs(edge.position_at(.5).X), math.sqrt(24))

    def test_lost_face_group_keeps_last_section_can_repair_or_break_exactly(self):
        graph, first, second, alt, dst = face_pair_graph()
        link, geometry = make_pair(graph, first, second)
        graph.edit(dst.id, parameters={'entities': [], 'links': [link]})
        broken = graph.without_features([second])
        row, = lost_projections(broken, dst.id)
        self.assertTrue(row.can_relink)
        self.assertTrue(row.can_break)
        assert_same_named_geometry(geometry.edges, broken.results[dst.id].linked_edges)
        repl, preview = make_pair(broken, first, alt, link_id=link['id'])
        restored = relink_lost_projection(broken, dst.id, link['id'], repl, preview)
        self.assertFalse(lost_projections(restored, dst.id))
        self.assertEqual(set(feature_dependencies(restored.features[-1])), {dst.input_id, first.id, alt.id})
        assert_same_named_geometry(preview.edges, restored.results[dst.id].linked_edges)
        independent = detach_sketch_links(broken, dst.id, (link['id'],)).without_features([first, alt])
        assert_same_named_geometry(geometry.edges, independent.results[dst.id].detached_edges)
        self.assertEqual(feature_dependencies(independent.features[-1]), {dst.input_id})

    def test_lost_geometry_recovers_automatically_when_crossing_returns(self):
        graph, first, second, _, dst = face_pair_graph()
        link, geometry = make_pair(graph, first, second)
        graph.edit(dst.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'shift': 9.})
        self.assertIn(link['id'], graph.link_issues[dst.id])
        assert_same_named_geometry(geometry.edges, graph.results[dst.id].linked_edges)
        graph.set_parameters({'shift': 3.})
        self.assertFalse(graph.link_issues)
        self.assertEqual(len(graph.results[dst.id].linked_edges), 2)
        for _, edge in graph.results[dst.id].linked_edges:
            self.assertAlmostEqual(abs(edge.position_at(.5).X), 4.)

    def test_clipped_sketch_intersection_keeps_profile_hole_and_rebuilds(self):
        graph, source, support, dst = planar_source_graph()
        link, geometry = make_clipped(graph, source, support)
        self.assertEqual(len(link['section_topology']), 2)
        self.assertEqual(len(geometry.edges), 3)
        graph.edit(dst.id, parameters={'entities': [], 'links': [link]})
        graph.set_parameters({'radius': 4., 'slot': 2.})
        self.assertFalse(graph.link_issues)
        for name, piece in graph.results[dst.id].linked_edges:
            self.assertIn(name, [key for key, _ in geometry.edges])
            self.assertAlmostEqual(piece.radius, 4.)
            self.assertGreaterEqual(abs(piece.position_at(.5).X), 1.)

    def test_native_topology_change_does_not_silently_replace_a_group(self):
        graph, source, support, dst = planar_source_graph()
        link, geometry = make_clipped(graph, source, support)
        graph.edit(dst.id, parameters={'entities': [], 'links': [link]})
        params = deepcopy(source.parameters)
        # Keep the same named circle but shift it entirely off the slot.
        params['points']['c'] = [5, 0]
        graph.edit(source.id, parameters=params)
        row, = lost_projections(graph, dst.id)
        self.assertEqual(row.identifier, link['id'])
        self.assertRegex(row.issue, 'split, merged')
        assert_same_named_geometry(geometry.edges, graph.results[dst.id].linked_edges)
        new, preview = make_clipped(graph, source, support, link_id=link['id'])
        old = graph.to_data()
        self.assertEqual(len(preview.edges), 1)
        with self.assertRaisesRegex(ValueError, 'same curve type and projection topology'):
            relink_lost_projection(graph, dst.id, link['id'], new, preview)
        self.assertEqual(graph.to_data(), old)

    def test_two_sketch_recipe_tracks_both_sources_and_clips_both_arcs(self):
        graph, a, b, dst = two_sketch_graph()
        link, geometry = pair_from_sketches(graph, a, b)
        self.assertEqual(link['direction_mode'], SKETCH_PAIR_GROUP)
        self.assertEqual(len(link['section_topology']), 2)
        self.assertEqual(len(geometry.edges), 2)
        graph.edit(dst.id, parameters={'entities': [], 'links': [link]})
        self.assertEqual(feature_dependencies(graph.features[-1]), {a.id, b.id, dst.input_id})
        graph.set_parameters({'height': 4.})
        for name, edge in graph.results[dst.id].linked_edges:
            self.assertIn(name, [key for key, _ in geometry.edges])
            for x, y, z in edge_positions(edge):
                self.assertAlmostEqual(z, 4.)
                self.assertGreaterEqual(x, -3. - 2e-6)
                self.assertLessEqual(x, 2. + 2e-6)
                self.assertAlmostEqual(x*x + y*y, 16., delta=2e-6)
        reverse, _ = pair_from_sketches(graph, b, a)
        self.assertTrue(same_surface_projection(link, reverse))

    def test_face_group_rejects_malformed_reference_and_topology(self):
        graph, a, b, _, _ = face_pair_graph()
        good, _ = make_pair(graph, a, b)
        for change in (
            {'kind': 'sketch_curve'}, {'source_face': {}}, {'target_face': good['source_face']},
            {'source_id': 'other'}, {'vector': [0, 0, 1]}, {'curve': 'name'},
            {'source_face': {**good['source_face'], 'body_frame': False}},
            {'target_face': {**good['target_face'], 'track_survivors': True}},
            {'section_topology': []}, {'section_topology': [{'closed': 1, 'types': ['LINE']}]},
            {'section_topology': [{'closed': True, 'types': [['LINE']]}]},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_surface_projection({**good, **change})

    def test_saved_group_detects_reordered_or_missing_curve_cache(self):
        graph, a, b, _, dst = face_pair_graph()
        link, geometry = make_pair(graph, a, b)
        plane = graph.results[dst.id].plane
        restored = restore_sketch_geometry(freeze_sketch_geometry(geometry, plane), plane, link['id'])
        verify_cached_section(link, restored)
        for corrupted in (restored.edges[1:], restored.edges[::-1]):
            with self.assertRaisesRegex(ValueError, 'linked curve identities'):
                verify_cached_section(link, LinkedSketchGeometry(corrupted, (), spatial=True))

    def test_lost_section_cannot_act_as_a_new_path_and_existing_pipe_is_blocked_then_restored(self):
        graph, first, second, _, dst = face_pair_graph()
        link, geometry = make_pair(graph, first, second)
        graph.edit(dst.id, parameters={'entities': [], 'links': [link]})
        token = 'derived:' + geometry.edges[0][0]
        self.assertIn(token, dict(projectable_sketch_curves(graph.results[dst.id])))
        pipe = Feature.create('Rib path preview', 'pipe', {'path': [[dst.id, token]], 'size': 1.}, dst.id)
        graph = graph.inserting(len(graph.features), [pipe])
        self.assertAlmostEqual(graph.results[pipe.id].volume, math.pi * .25 * 12)
        graph.set_parameters({'shift': 9.})
        self.assertNotIn(token, dict(projectable_sketch_curves(graph.results[dst.id])))
        self.assertIn(pipe.id, graph.blocked)
        self.assertIn('linked intersection', graph.blocked[pipe.id])
        self.assertNotIn(pipe.id, graph.results)
        self.assertEqual(len(graph.results[dst.id].linked_edges), 2)
        graph.set_parameters({'shift': 3.})
        self.assertNotIn(pipe.id, graph.blocked)
        self.assertAlmostEqual(graph.results[pipe.id].volume, math.pi * .25 * 12)

    def test_linked_include_that_consumes_a_section_cannot_turn_stale_curve_into_geometry(self):
        graph, first, second, _, dst = face_pair_graph()
        link, geometry = make_pair(graph, first, second)
        graph.edit(dst.id, parameters={'entities': [], 'links': [link]})
        result = graph.results[dst.id]
        downstream, _ = make_sketch_link('include', 'sketch_curve', dst.id, result, 0, None, result.plane)
        user = Feature.create('3D path', 'planar_sketch', {'entities': [], 'links': [downstream]}, dst.input_id)
        graph = graph.inserting(len(graph.features), [user])
        self.assertEqual(len(graph.results[user.id].linked_edges), 1)
        graph.set_parameters({'shift': 9.})
        self.assertIn(user.id, graph.blocked)
        self.assertEqual(len(graph.results[dst.id].linked_edges), 2)
        graph.set_parameters({'shift': 1.})
        self.assertIn(user.id, graph.results)
        old = graph.results[user.id].linked_edges[0][1]
        for a, b in zip(edge_positions(geometry.edges[0][1]), edge_positions(old)):
            assert_point(a, b)

    def test_spatial_group_on_edit_plane_stays_reference_only_including_after_detaching(self):
        a = round_support('cylinder', [5, 10])
        b = round_support('box', [14, 14, 4], (0, 0, -2))
        plane = Feature.create('XY', 'datum_plane', {})
        dst = Feature.create('Sketch', 'planar_sketch', {'entities': []}, plane.id)
        graph = FeatureGraph([a, b, plane, dst])
        shape_a, shape_b = graph.results[a.id], graph.results[b.id]
        i = next(i for i, face in enumerate(shape_a.faces()) if face.geom_type == cad.GeomType.CYLINDER)
        j = max(range(len(shape_b.faces())), key=lambda idx: shape_b.faces()[idx].center().Z)
        link, preview = make_face_pair_intersection(a.id, shape_a, graph.body_names[a.id], i,
                                                    b.id, shape_b, graph.body_names[b.id], j)
        graph.edit(dst.id, parameters={'entities': [], 'links': [link]})
        result = graph.results[dst.id]
        self.assertTrue(preview.edges)
        self.assertFalse(result.off_plane_edge_names)
        self.assertFalse(result.profiles)
        self.assertEqual(result.reference_section_curves, frozenset(name for name, _ in preview.edges))
        independent = detach_sketch_links(graph, dst.id, (link['id'],)).without_features([a, b])
        self.assertFalse(independent.results[dst.id].profiles)
        assert_same_named_geometry(preview.edges, independent.results[dst.id].detached_edges)

    def test_pipe_closed_seam_branch_reuses_both_analytic_edges_as_one_path(self):
        a = round_support('sphere', [5])
        b = round_support('sphere', [5], (3, 0, 0))
        plane = Feature.create('XY', 'datum_plane', {})
        dst = Feature.create('Sketch', 'planar_sketch', {'entities': []}, plane.id)
        graph = FeatureGraph([a, b, plane, dst])
        link, geometry = make_face_pair_intersection(a.id, graph.results[a.id], graph.body_names[a.id], 0,
                                                    b.id, graph.results[b.id], graph.body_names[b.id], 0)
        graph.edit(dst.id, parameters={'entities': [], 'links': [link]})
        expected = 2 * math.pi * math.sqrt(22.75)
        from UI.model.sketch_pipe import pipe_path, section_pipe_paths
        from UI.model.thin_tangent_chain import candidate_curves

        sketch = graph.results[dst.id]
        choices = {(dst.id, name) for name in candidate_curves(sketch, spatial_sections=True)}
        path, = section_pipe_paths(dst.id, sketch, choices)
        self.assertEqual(len(path), 2)
        self.assertEqual(len(geometry.edges), 2)
        resolved = pipe_path([list(ref) for ref in path], graph.results)
        self.assertAlmostEqual(sum(edge.length for edge in resolved), expected)
        self.assertFalse(section_pipe_paths(dst.id, sketch, {path[0]}))
        assert_point(resolved[-1].position_at(1.), resolved[0].position_at(0.))

    def test_face_pair_archive_round_trip_and_old_version_refusal(self):
        graph, a, b, _, dst = face_pair_graph()
        link, geometry = make_pair(graph, a, b)
        graph.edit(dst.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            good = Path(folder) / 'good.fcad'
            save_snapshot(good, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(good) as z:
                parts = {name: z.read(name) for name in z.namelist()}
            manifest = json.loads(parts['manifest.json'])
            self.assertEqual(manifest['version'], 261)
            restored = load_snapshot(good, include_feature_graph=True)[-1]
            assert_same_named_geometry(geometry.edges, restored.results[dst.id].linked_edges)
            restored.set_parameters({'shift': 3.})
            self.assertNotEqual(edge_positions(restored.results[dst.id].linked_edges[0][1]),
                                edge_positions(geometry.edges[0][1]))
            manifest['version'] = 260
            old = Path(folder) / 'old.fcad'
            with zipfile.ZipFile(old, 'w') as archive:
                for name, body in parts.items():
                    archive.writestr(name, json.dumps(manifest) if name == 'manifest.json' else body)
            with self.assertRaises(ValueError):
                load_snapshot(old, include_feature_graph=True)


    def test_detached_only_spatial_group_retains_the_archive_guard_and_reference_only_semantics(self):
        graph, a, b, _, dst = face_pair_graph()
        link, geometry = make_pair(graph, a, b)
        graph.edit(dst.id, parameters={'entities': [], 'links': [link]})
        graph = detach_sketch_links(graph, dst.id, (link['id'],)).without_features([a, b])
        self.assertFalse(graph.features[-1].parameters['links'])
        with TemporaryDirectory() as folder:
            good = Path(folder) / 'detached.fcad'
            save_snapshot(good, graph.latest_solid, [], [], feature_graph=graph)
            with zipfile.ZipFile(good) as z:
                self.assertEqual(json.loads(z.read('manifest.json'))['version'], 261)
            restored = load_snapshot(good, include_feature_graph=True)[-1]
        result = restored.results[dst.id]
        assert_same_named_geometry(geometry.edges, result.detached_edges)
        self.assertFalse(result.profiles)
        self.assertEqual(len(result.reference_section_curves), 2)


class SectionReviewControlsTest(unittest.TestCase):
    def owner(self, manager):
        owner = owner_fixture.IndependentSketchProjectionTest.owner(self, manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        statuses = []
        owner.report_status = statuses.append

        def show(panel):
            panel.session = manager.sketch_modifier
            owner.sketch_modifier_panel = panel
            panel.show()
            self.addCleanup(viewport_fixture.dispose_viewport_test_widget, panel)

        owner.show_sketch_modifier_panel = show
        return owner, statuses

    def choose(self, owner, first, second, *, second_title):
        def pick(kind, title, *, allowed=None):
            option = second.id if title == second_title else first.id
            self.assertIn(option, allowed)
            return option
        owner.choose_sketch_link_source = pick

    def face_preview(self, owner, manager, graph, first, second, *, indices=None, second_title='Choose the Second Solid'):
        self.choose(owner, first, second, second_title=second_title)
        self.assertTrue(owner.start_sketch_surface_projection(face_pair=True))
        panel = owner.sketch_modifier_panel
        session = manager.sketch_modifier
        self.assertIsNotNone(session)
        self.assertTrue(session.source_actor.GetPickable())
        self.assertFalse(session.target_actor.GetPickable())
        i, j = indices if indices is not None else selections(graph, first, second)[2:]
        session._picked_source = lambda: i
        session._picked_target = lambda: j
        manager._on_click()
        self.assertFalse(session.source_actor.GetPickable())
        self.assertTrue(session.target_actor.GetPickable())
        manager._on_click()
        self.assertEqual(len(session.review_rows), 2)
        for actor in session.preview:
            self.assertFalse(actor.GetPickable())
        return panel, session

    def test_two_face_preview_review_select_reset_and_explicit_atomic_commit(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, _, dst = face_pair_graph()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, dst, graph)
        owner, errors = self.owner(manager)
        old = graph.to_data()
        panel, session = self.face_preview(owner, manager, graph, first, second)
        review = panel.findChild(SketchIntersectionReview)
        self.assertIsNotNone(review)
        self.assertTrue(review.isVisible())
        self.assertEqual(review.rows.topLevelItemCount(), 2)
        review.rows.setCurrentItem(review.rows.topLevelItem(1))
        self.assertEqual(session.highlighted_section, '1:2')
        self.assertAlmostEqual(session.section_actors['1:1'][0].GetProperty().GetOpacity(), .24)
        self.assertEqual(manager.history_edit_graph.to_data(), old)
        QtTest.QTest.mouseClick(review.clear, QtCore.Qt.LeftButton)
        self.assertIsNone(session.highlighted_section)
        self.assertAlmostEqual(session.section_actors['1:1'][0].GetProperty().GetOpacity(), 1.)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        saved = manager.history_edit_graph.to_data()
        self.assertNotEqual(saved, old)
        self.assertEqual(len(manager.history_edit_graph.results[dst.id].linked_edges), 2)
        self.assertEqual(review.rows.topLevelItemCount(), 0)
        self.assertTrue(session.source_actor.GetPickable())
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), old)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), saved)

    def test_actual_face_pair_review_names_outer_and_inner_torus_loops(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, plate, ring, dst = nested_face_pair_graph()
        indices, (_, expected) = make_nested_pair(graph, plate, ring)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, dst, graph)
        owner, errors = self.owner(manager)
        panel, session = self.face_preview(owner, manager, graph, plate, ring, indices=indices)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual([review.rows.topLevelItem(i).text(0) for i in range(2)],
                         ['Outer section loop', 'Inner section loop 1'])
        review.rows.setCurrentItem(review.rows.topLevelItem(1))
        self.assertEqual(session.highlighted_section, '1:2')
        self.assertEqual(graph.results[dst.id].linked_edges, ())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        committed = manager.history_edit_graph.results[dst.id].linked_edges
        self.assertEqual([edge.radius for _, edge in committed], [edge.radius for _, edge in expected.edges])
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.results[dst.id].linked_edges, ())

    def test_tilted_pair_preview_highlights_only_one_reviewed_native_loop(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, sheet, torus, dst = tilted_native_pair_graph()
        side = next(i for i, face in enumerate(graph.results[torus.id].faces()) if face.geom_type == cad.GeomType.TORUS)
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, dst, graph)
        owner, errors = self.owner(manager)
        panel, session = self.face_preview(owner, manager, graph, sheet, torus, indices=(0, side),
                                           second_title='Choose the Second Body')
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual([review.rows.topLevelItem(i).text(0) for i in range(2)],
                         ['Outer section loop', 'Inner section loop 1'])
        self.assertEqual([(row.pieces, row.closed) for row in session.review_rows],
                         [(3, True), (1, True)])
        review.rows.setCurrentItem(review.rows.topLevelItem(1))
        self.assertEqual(session.highlighted_section, '1:2')
        self.assertEqual(len(session.section_actors['1:1']), 3)
        self.assertEqual(len(session.section_actors['1:2']), 1)
        self.assertEqual(graph.results[dst.id].linked_edges, ())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        result = manager.history_edit_graph.results[dst.id]
        self.assertEqual(len(result.linked_edges), 4)
        self.assertFalse(result.profiles)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertFalse(errors)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.results[dst.id].linked_edges, ())

    def test_face_pair_cancel_clears_previews_without_history_change(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, _, dst = face_pair_graph()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, dst, graph)
        owner, _ = self.owner(manager)
        old = graph.to_data()
        panel, session = self.face_preview(owner, manager, graph, first, second)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(session.preview, [])
        self.assertEqual(session.section_actors, {})
        self.assertFalse(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), old)

    def test_paired_sketch_opt_in_shows_both_edges_of_two_disconnected_arcs(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, dst = two_sketch_graph()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, dst, graph)
        owner, _ = self.owner(manager)
        self.choose(owner, first, second, second_title='Choose the Second Sketch')
        self.assertTrue(owner.start_sketch_surface_projection(sketch_pair=True))
        panel = owner.sketch_modifier_panel
        keep = panel.findChild(QtWidgets.QCheckBox, 'sketchIntersectionAllCurves')
        self.assertFalse(keep.isChecked())
        session = manager.sketch_modifier
        session._picked_source = lambda: next(iter(session.lines))
        session._picked_target = lambda: next(iter(session.target_actors.values()))
        manager._on_click()
        manager._on_click()
        self.assertFalse(session.preview_link)
        keep.setChecked(True)
        self.assertEqual(session.preview_link['direction_mode'], SKETCH_PAIR_GROUP)
        self.assertEqual(len(session.review_rows), 2)
        self.assertEqual(len(session.preview), 2)
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertEqual(len(manager.history_edit_graph.results[dst.id].linked_edges), 2)

    def test_pipe_review_dropdown_picks_one_branch_without_moving_the_original_bodies(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        from UI.main.pipe_dialog import PipeDialog

        graph, first, second, _, dst = face_pair_graph()
        link, geometry = make_pair(graph, first, second)
        graph.edit(dst.id, parameters={'entities': [], 'links': [link]})
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, dst, graph)
        manager.sketch_editing = False
        manager.history_edit_id = None
        panel = PipeDialog(manager)
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, panel)
        self.addCleanup(panel.reject)
        panel.sketch.setCurrentIndex(panel.sketch.findData(dst.id))
        self.assertEqual(panel.section_path.count(), 3)
        panel.size.load_parameter(1., panel.size.variables)
        panel.section_path.setCurrentIndex(2)
        panel.refresh()
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        name = geometry.edges[1][0]
        self.assertEqual(panel.feature.parameters['path'], [[dst.id, f'derived:{name}']])
        self.assertEqual(len(panel.path), 1)
        source = graph.latest_solid.solids()
        self.assertTrue(all(original.is_same(saved) for original, saved in zip(source, panel.result_shape.solids())))
        self.assertIs(manager.parametric_graph, graph)

    def test_the_old_panel_cannot_apply_after_document_edit_context_changes(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        graph, first, second, _, dst = face_pair_graph()
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, dst, graph)
        owner, _ = self.owner(manager)
        panel, session = self.face_preview(owner, manager, graph, first, second)
        replacement = FeatureGraph.from_data(manager.history_edit_graph.to_data())
        manager.history_edit_graph = replacement
        old = replacement.to_data()
        self.assertFalse(session.confirm())
        self.assertEqual(replacement.to_data(), old)
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
