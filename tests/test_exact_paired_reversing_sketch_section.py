"""Both authored spline knot paths survive exact spatial section construction."""

from unittest import TestCase

import build123d as cad
from OCP.Geom import Geom_BSplineCurve
from OCP.TColStd import TColStd_Array1OfInteger, TColStd_Array1OfReal
from OCP.TColgp import TColgp_Array1OfPnt

from UI.model.exact_paired_reversing_sketch_section import (
    exact_paired_reversing_sketch_intersection, paired_reversing_sketch_witness, valid_paired_reversing_sketch_roles,
)
from UI.model.parallel_sweep_native import _spans
from UI.model.sketch_surface_intersections import make_curve_edge
from test_exact_multi_reversing_sketch_section import two_spans
from test_exact_reversing_sketch_section import shapes


def curved_guide(*, knot=.15, midpoint_offset=0.):
    low, high = -.5, .5
    poles = TColgp_Array1OfPnt(1, 5)
    station = (low, (low + knot) / 2., knot, (knot + high) / 2. + midpoint_offset, high)
    for index, (x, z) in enumerate(zip(station, (2., 2.8, 4., 3.8, 5.), strict=True), 1):
        poles.SetValue(index, cad.Vector(x, 0., z).to_pnt())
    knots = TColStd_Array1OfReal(1, 3)
    multiplicities = TColStd_Array1OfInteger(1, 3)
    for index, (u, count) in enumerate(zip((0., .6, 1.), (3, 2, 3), strict=True), 1):
        knots.SetValue(index, u)
        multiplicities.SetValue(index, count)
    return make_curve_edge(Geom_BSplineCurve(poles, knots, multiplicities, 2))


def section(driver, guide, first=(0., 0., 1.), second=(0., -1., 0.)):
    return exact_paired_reversing_sketch_intersection(driver, first, guide, second)


class ExactPairedReversingSketchSectionTest(TestCase):
    def assert_native_feet(self, branches, driver, guide):
        drivers, guides = (tuple(span.edge() for span in _spans((edge,))) for edge in (driver, guide))
        for branch in branches:
            for index, (piece, (ix, iy)) in enumerate(zip(branch.pieces, branch.spans, strict=True)):
                self.assertEqual(piece.geom_type, cad.GeomType.BEZIER)
                if index:
                    self.assertLess((piece.position_at(0.) - branch.pieces[index - 1].position_at(1.)).length, 1.e-7)
                for t in (0., .11, .38, .62, .89, 1.):
                    x, y, z = piece.position_at(t)
                    self.assertLess(drivers[ix - 1].distance_to(cad.Vertex(x, y, 0.)), 1.e-7)
                    self.assertLess(guides[iy - 1].distance_to(cad.Vertex(x, 0., z)), 1.e-7)

    def test_driver_crosses_one_guide_knot_in_both_directions_without_splitting_branches(self):
        driver, _ = shapes(weights=(1., .89, 1.15, 1.))
        guide = curved_guide()
        branches = section(driver, guide)
        self.assertEqual([branch.spans for branch in branches], [
            ((1, 1), (1, 2)), ((1, 2), (1, 1)), ((1, 1), (1, 2)),
        ])
        for branch in branches:
            self.assertAlmostEqual(branch.pieces[0].position_at(1.).X, .15, places=7)
            self.assertAlmostEqual(branch.pieces[1].position_at(0.).Z, 4., places=7)
        self.assert_native_feet(branches, driver, guide)
        witness = paired_reversing_sketch_witness(branches)
        for normals in (((0., 0., -1.), (0., -1., 0.)), ((0., 0., 1.), (0., 1., 0.))):
            self.assertEqual(paired_reversing_sketch_witness(section(driver, guide, *normals)), witness)
        reversed_guide = section(driver, guide.reversed())
        self.assertEqual([branch.spans for branch in reversed_guide], [
            ((1, 2), (1, 1)), ((1, 1), (1, 2)), ((1, 2), (1, 1)),
        ])
        self.assert_native_feet(reversed_guide, driver, guide.reversed())

    def test_same_branch_can_walk_through_both_original_knot_families(self):
        driver, guide = two_spans(), curved_guide()
        branches = section(driver, guide)
        joined, = [branch for branch in branches
                   if any(a[0] != b[0] for a, b in zip(branch.spans, branch.spans[1:]))]
        self.assertTrue(any(a[1] != b[1] for a, b in zip(joined.spans, joined.spans[1:])))
        self.assertEqual(joined.span_counts, (2, 2))
        self.assert_native_feet(branches, driver, guide)

    def test_guide_knot_contact_and_simultaneous_driver_knot_are_not_guessed(self):
        tangent = cad.Edge.make_bezier((-.85, 1., 0.), (1.15, 2., 0.), (-.85, 3., 0.))
        with self.assertRaisesRegex(ValueError, 'without tangency'):
            section(tangent, curved_guide())
        with self.assertRaisesRegex(ValueError, 'coincides with an original driver knot'):
            section(two_spans(), curved_guide(knot=0.))
        driver, _ = shapes()
        with self.assertRaisesRegex(ValueError, 'affine native guide spans'):
            section(driver, curved_guide(midpoint_offset=.12))

    def test_saved_witness_rejects_jumps_wrong_authored_donors_and_malformed_piece_types(self):
        driver, _ = shapes()
        roles, topology = paired_reversing_sketch_witness(section(driver, curved_guide()))
        self.assertTrue(valid_paired_reversing_sketch_roles(roles, topology))
        for corrupted in (roles[::-1],
                          [roles[0].replace('1.1,1.2', '1.2,1.1'), *roles[1:]],
                          [roles[0].replace('1.1,1.2', '1.1,1.1'), *roles[1:]],
                          [roles[0].replace('1.1,1.2', '1.1,2.2'), *roles[1:]],
                          [roles[0].replace('/1.2', '/1.02'), *roles[1:]]):
            self.assertFalse(valid_paired_reversing_sketch_roles(corrupted, topology), corrupted)
        self.assertFalse(valid_paired_reversing_sketch_roles(roles, [{'closed': False, 'types': ['BSPLINE']}] * 3))


def guide_parameters(knot):
    keys = [f'g{i}' for i in range(5)]
    xs = (-.5, (-.5 + knot) / 2., knot, (knot + .5) / 2., .5)
    return {
        'points': {name: [x, z] for name, x, z in zip(keys, xs, (2., 2.8, 4., 3.8, 5.), strict=True)},
        'entities': [{'type': 'nurbs', 'degree': 2, 'points': keys, 'weights': [1.] * 5,
                      'knots': [0.] * 3 + [.6] * 2 + [1.] * 3}],
    }


def linked_paired_sources():
    from test_exact_multi_reversing_sketch_section import linked_multi_driver

    graph, driver, guide, receiver = linked_multi_driver()
    graph.edit(guide.id, parameters=guide_parameters(.15))
    return graph, driver, guide, receiver


class ExactPairedReversingSketchLinkTest(TestCase):
    def test_roundtrip_rebuild_and_loss_preserve_named_pieces_and_both_knot_sequences(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile

        from test_exact_closed_conic_sketch_section import linked_recipe
        from UI.model.exact_multi_reversing_sketch_section import EXACT_MULTI_REVERSING_SKETCH_SECTION
        from UI.model.exact_paired_reversing_sketch_section import (
            EXACT_PAIRED_REVERSING_SKETCH_ARCHIVE, EXACT_PAIRED_REVERSING_SKETCH_SECTION,
        )
        from UI.model.sketch_lost_projections import lost_projections
        from UI.model.snapshot import load_snapshot, save_snapshot

        graph, driver, guide, receiver = linked_paired_sources()
        link, geometry = linked_recipe(graph, driver, guide)
        self.assertEqual(link['direction_mode'], EXACT_PAIRED_REVERSING_SKETCH_SECTION)
        self.assertTrue(any(role.endswith('/2.2') for role in link['section_roles']))
        with self.assertRaisesRegex(ValueError, 'one native affine'):
            linked_recipe(graph, driver, guide, preserve_exact_mode=EXACT_MULTI_REVERSING_SKETCH_SECTION)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            normal, old = Path(folder, 'paired.fcad'), Path(folder, 'old.fcad')
            save_snapshot(normal, None, [], [], feature_graph=graph)
            replay = load_snapshot(normal, include_feature_graph=True)[-1]
            with ZipFile(normal) as exact, ZipFile(old, 'w') as legacy:
                manifest = json.loads(exact.read('manifest.json'))
                self.assertEqual(manifest['version'], EXACT_PAIRED_REVERSING_SKETCH_ARCHIVE)
                for name in exact.namelist():
                    legacy.writestr(name, json.dumps({**manifest, 'version': 850})
                                    if name == 'manifest.json' else exact.read(name))
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(old)
        names = [name for name, _ in geometry.edges]
        self.assertEqual([name for name, _ in replay.results[receiver.id].linked_edges], names)
        replay.edit(guide.id, parameters=guide_parameters(.19))
        moved = replay.results[receiver.id].linked_edges
        self.assertFalse(lost_projections(replay, receiver.id))
        self.assertEqual([name for name, _ in moved], names)
        self.assertTrue(any(abs(before.length - after.length) > 1.e-6
                            for (_, before), (_, after) in zip(geometry.edges, moved, strict=True)))
        replay.edit(guide.id, parameters=guide_parameters(0.))
        cached = replay.results[receiver.id]
        self.assertEqual(lost_projections(replay, receiver.id)[0].identifier, link['id'])
        self.assertEqual(set(cached.unresolved_section_curves), set(names))
        for (_, last_good), (_, retained) in zip(moved, cached.linked_edges, strict=True):
            self.assertAlmostEqual(last_good.length, retained.length, places=8)
        replay.edit(guide.id, parameters=guide_parameters(.15))
        self.assertFalse(lost_projections(replay, receiver.id))
        self.assertEqual([name for name, _ in replay.results[receiver.id].linked_edges], names)


def aligned_section(driver, guide, first=(0., 0., 1.), second=(0., -1., 0.)):
    return exact_paired_reversing_sketch_intersection(driver, first, guide, second, aligned_knots=True)


class ExactAlignedReversingSketchSectionTest(TestCase):
    assert_native_feet = ExactPairedReversingSketchSectionTest.assert_native_feet

    def test_exact_common_knot_advances_both_physical_owners_once(self):
        driver, guide = two_spans(), curved_guide(knot=0.)
        branches = aligned_section(driver, guide)
        joint, = [branch for branch in branches if any(a[0] != b[0] for a, b in zip(branch.spans, branch.spans[1:]))]
        owner_pairs = list(zip(joint.spans, joint.spans[1:]))
        self.assertIn(((1, 1), (2, 2)), owner_pairs)
        index = owner_pairs.index(((1, 1), (2, 2)))
        self.assertAlmostEqual(joint.pieces[index].position_at(1.).X, 0., places=9)
        self.assertAlmostEqual(joint.pieces[index].position_at(1.).Z, 4., places=9)
        self.assertLess((joint.pieces[index].position_at(1.) - joint.pieces[index + 1].position_at(0.)).length, 1.e-7)
        self.assert_native_feet(branches, driver, guide)
        roles, topology = paired_reversing_sketch_witness(branches, aligned_knots=True)
        self.assertTrue(valid_paired_reversing_sketch_roles(roles, topology, aligned_knots=True))
        self.assertFalse(valid_paired_reversing_sketch_roles(roles, topology))
        for normals in (((0., 0., -1.), (0., -1., 0.)), ((0., 0., 1.), (0., 1., 0.))):
            flipped = aligned_section(driver, guide, *normals)
            self.assertEqual(paired_reversing_sketch_witness(flipped, aligned_knots=True), (roles, topology))
        reversed_guide = aligned_section(driver, guide.reversed())
        self.assertTrue(any(((1, 2), (2, 1)) in zip(b.spans, b.spans[1:]) for b in reversed_guide))
        self.assert_native_feet(reversed_guide, driver, guide.reversed())

    def test_nearby_or_ordinary_crossings_are_not_upgraded_to_aligned(self):
        driver = two_spans()
        for knot in (-.02, .02, -1.e-8, 1.e-8):
            with self.subTest(knot=knot), self.assertRaisesRegex(ValueError, 'no longer meet'):
                aligned_section(driver, curved_guide(knot=knot))

    def test_knot_where_driver_turns_at_guide_boundary_refuses_both_recipes(self):
        driver, guide = two_spans(outgoing_x=-4.), curved_guide(knot=0.)
        for attempt in (section, aligned_section):
            with self.subTest(attempt=attempt), self.assertRaisesRegex(ValueError, 'two-sided transverse crossing'):
                attempt(driver, guide)


def linked_aligned_sources():
    graph, driver, guide, receiver = linked_paired_sources()
    graph.edit(guide.id, parameters=guide_parameters(0.))
    return graph, driver, guide, receiver


class ExactAlignedReversingSketchLinkTest(TestCase):
    def test_roundtrip_requires_aligned_events_and_does_not_change_to_the_older_mode(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from zipfile import ZipFile

        from test_exact_closed_conic_sketch_section import linked_recipe
        from UI.model.exact_paired_reversing_sketch_section import (
            AlignedReversingKnotRequired, EXACT_ALIGNED_REVERSING_SKETCH_ARCHIVE,
            EXACT_ALIGNED_REVERSING_SKETCH_SECTION, EXACT_PAIRED_REVERSING_SKETCH_SECTION,
        )
        from UI.model.project_to_surface import validate_surface_projection
        from UI.model.sketch_lost_projections import lost_projections
        from UI.model.snapshot import load_snapshot, save_snapshot

        graph, driver, guide, receiver = linked_aligned_sources()
        link, geometry = linked_recipe(graph, driver, guide)
        self.assertEqual(link['direction_mode'], EXACT_ALIGNED_REVERSING_SKETCH_SECTION)
        self.assertTrue(any('1.1,2.2' in role for role in link['section_roles']))
        validate_surface_projection(link)
        with self.assertRaisesRegex(ValueError, 'directed boundary witness'):
            validate_surface_projection({**link, 'direction_mode': EXACT_PAIRED_REVERSING_SKETCH_SECTION})
        with self.assertRaises(AlignedReversingKnotRequired):
            linked_recipe(graph, driver, guide, preserve_exact_mode=EXACT_PAIRED_REVERSING_SKETCH_SECTION)
        graph.edit(receiver.id, parameters={'entities': [], 'links': [link]})
        with TemporaryDirectory() as folder:
            normal, old = Path(folder, 'aligned.fcad'), Path(folder, 'old.fcad')
            save_snapshot(normal, None, [], [], feature_graph=graph)
            replay = load_snapshot(normal, include_feature_graph=True)[-1]
            with ZipFile(normal) as exact, ZipFile(old, 'w') as legacy:
                manifest = json.loads(exact.read('manifest.json'))
                self.assertEqual(manifest['version'], EXACT_ALIGNED_REVERSING_SKETCH_ARCHIVE)
                for name in exact.namelist():
                    legacy.writestr(name, json.dumps({**manifest, 'version': 851})
                                    if name == 'manifest.json' else exact.read(name))
            with self.assertRaisesRegex(ValueError, 'projection archive'):
                load_snapshot(old)
        names = [name for name, _ in geometry.edges]
        self.assertEqual([name for name, _ in replay.results[receiver.id].linked_edges], names)
        coordinates = guide_parameters(0.)
        coordinates['points'] = {name: [x, z + .26] for name, (x, z) in coordinates['points'].items()}
        replay.edit(guide.id, parameters=coordinates)
        moved = replay.results[receiver.id].linked_edges
        self.assertEqual([name for name, _ in moved], names)
        self.assertFalse(lost_projections(replay, receiver.id))
        self.assertAlmostEqual(moved[0][1].position_at(.3).Z - geometry.edges[0][1].position_at(.3).Z, .26)
        replay.edit(guide.id, parameters=guide_parameters(.02))
        self.assertEqual(lost_projections(replay, receiver.id)[0].identifier, link['id'])
        result = replay.results[receiver.id]
        self.assertEqual(set(result.unresolved_section_curves), set(names))
        for (_, last_good), (_, cached) in zip(moved, result.linked_edges, strict=True):
            self.assertAlmostEqual(last_good.length, cached.length, places=8)
        attempted, _ = linked_recipe(replay, driver, guide)
        self.assertEqual(attempted['direction_mode'], EXACT_PAIRED_REVERSING_SKETCH_SECTION)
        replay.edit(guide.id, parameters=guide_parameters(0.))
        self.assertFalse(lost_projections(replay, receiver.id))
        self.assertEqual([name for name, _ in replay.results[receiver.id].linked_edges], names)
