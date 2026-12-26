"""Partial replacement keeps individually proved projections in more than one sketch."""
from dataclasses import replace
from unittest import TestCase

from test_external_compatible_replacement import ExternalExactReplacementTest
from test_external_component_reference import save
from test_external_partial_stock_suffix import ExternalPartialStockSuffixTest, changed_source
from test_external_replacement_prefix_datum import root_design
from test_external_retained_face_pad import projected_pad
from test_external_retained_projection import projected_edges
from test_external_retained_vertices import projected_vertex, terminal_sketch
from UI.model.external_component import prepare_external_insert, prepare_external_replacement
from UI.model.external_replacement_stock_suffix import independent_suffix, verify_suffix
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot


def three_sketches(parts, *, bad_penultimate=False, extra_vertex=True):
    early_a = Feature.create('Original first world plane', 'datum_plane', {'origin': [7., -4., 20.]})
    early_b = Feature.create('Original second world plane', 'datum_plane', {'origin': [4., 1., 6.]})
    stock = parts.neighbor
    graph, key = prepare_external_insert(FeatureGraph([early_a, early_b, stock]), parts.old, (0, 30, 0), (0, 0, 90))
    stock_id, discarded, kept = graph.body_names[key]
    first_link, _ = projected_vertex(graph, kept, early_a.id, 0)
    graph, first_sketch = terminal_sketch(graph, early_a, [first_link])
    move = Feature.create('Move independently retained stock', 'move', {
        'translation': [4., 3., 1.], 'body_targets': [stock_id],
    }, key)
    graph = graph.inserting(len(graph.features), [move])
    edge, = projected_edges(graph, [discarded if bad_penultimate else kept], datum=early_b).parameters['links']
    graph, second_sketch = terminal_sketch(graph, early_b, [edge])
    graph, third_sketch, pad = projected_pad(parts, assembly=graph, datum=early_a)
    if extra_vertex:
        original = graph.feature_step(third_sketch.id)
        point, _ = projected_vertex(graph, kept, early_a.id, 2, source_id=key)
        graph.edit(third_sketch.id, parameters={**original.parameters, 'links': [point, *original.parameters['links']]})
    return graph, key, (early_a, early_b), (first_sketch, second_sketch, third_sketch), pad, move, kept


class ExternalMultipleRetainedSketchesTest(TestCase):
    def setUp(self):
        self.parts = ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def assertExactSketch(self, original, rebuilt, sketch_id):
        before, after = original.results[sketch_id], rebuilt.results[sketch_id]
        self.assertEqual(before.plane.location, after.plane.location)
        self.assertEqual(before.profile_keys, after.profile_keys)
        self.assertEqual(original.feature_step(sketch_id), rebuilt.feature_step(sketch_id))
        self.assertFalse(rebuilt.link_issues.get(sketch_id))
        self.assertEqual(len(before.linked_points), len(after.linked_points))
        self.assertEqual(len(before.linked_edges), len(after.linked_edges))
        for a, b in zip(before.linked_points, after.linked_points, strict=True):
            self.assertLess((a - b).length, 1.e-8)
        for (name, a), (other, b) in zip(before.linked_edges, after.linked_edges, strict=True):
            self.assertEqual(name, other)
            self.assertEqual(a.geom_type, b.geom_type)
            for t in (0., .33, .77, 1.):
                self.assertLess((a.position_at(t) - b.position_at(t)).length, 1.e-8)

    def test_multiple_sketches_two_earlier_planes_and_face_pad_with_ordered_vertex_reopen(self):
        graph, key, datums, sketches, pad, move, kept = three_sketches(self.parts)
        self.assertFalse(graph.link_issues)
        self.assertFalse(graph.blocked)
        baseline = graph.to_data()
        self.assertTrue(all(graph.feature_precedes(datum.id, key) for datum in datums))
        self.assertTrue(graph.feature_precedes(sketches[0].id, move.id))
        self.assertTrue(graph.feature_precedes(move.id, sketches[1].id))
        saved = graph.feature_step(key)
        plan = independent_suffix(graph, saved, {kept})
        self.assertEqual(set(plan.prefix_datums), {datum.id for datum in datums})
        self.assertEqual(tuple(p.sketch_id for p in plan.projections), tuple(s.id for s in sketches[:2]))
        self.assertEqual(plan.face_pad.sketch_id, sketches[2].id)
        self.assertEqual(len(plan.face_pad.vertices), 1)
        revision = changed_source(self.parts)
        candidate = prepare_external_replacement(graph, key, revision)
        self.assertEqual(graph.to_data(), baseline)
        self.assertTrue(verify_suffix(graph, candidate, saved, plan, {kept}))
        for datum in datums:
            self.assertIs(candidate.results[datum.id], graph.results[datum.id])
        for sketch in sketches:
            self.assertExactSketch(graph, candidate, sketch.id)
        self.assertEqual(candidate.latest_solid_id, pad.id)
        self.assertEqual(candidate.body_names[pad.id][-1], graph.body_names[pad.id][-1])
        self.assertAlmostEqual(candidate.results[pad.id].solids()[-1].volume, 24., places=8)
        center = candidate.results[pad.id].solids()[0].center()
        self.assertEqual(tuple(round(n, 8) for n in center), (54., 3., 1.))
        path = self.parts.directory / 'three-projected-sketches.fcad'
        save(path, candidate)
        (self.parts.directory / revision.basename).unlink()
        reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), candidate.to_data())
        self.assertFalse(reopened.link_issues)
        for sketch in sketches:
            self.assertExactSketch(candidate, reopened, sketch.id)

    def test_many_reference_sketches_without_pad_keep_valid_last_solid_and_resolve_on_both_planes(self):
        graph, key, early, kept = root_design(self.parts, False)
        later = Feature.create('Later independent datum', 'datum_plane', {'origin': [2., 3., 4.]})
        graph = graph.inserting(len(graph.features), [later])
        sketches = []
        for i, datum in enumerate((early, later, early, later)):
            vertex, _ = projected_vertex(graph, kept, datum.id, i)
            graph, sketch = terminal_sketch(graph, datum, [vertex])
            sketches.append(sketch)
        revised = changed_source(self.parts)
        actual = prepare_external_replacement(graph, key, revised)
        self.assertEqual(actual.latest_solid_id, key)
        self.assertIs(actual.results[early.id], graph.results[early.id])
        self.assertEqual(actual.results[later.id].location, graph.results[later.id].location)
        self.assertFalse(actual.link_issues)
        for sketch in sketches:
            self.assertExactSketch(graph, actual, sketch.id)
        vertex, _ = projected_vertex(graph, kept, early.id, 5)
        excessive, _ = terminal_sketch(graph, early, [vertex])
        self.assertIsNone(independent_suffix(excessive, excessive.feature_step(key), {kept}))
        with self.assertRaisesRegex(ValueError, 'no dependents'):
            prepare_external_replacement(excessive, key, revised)

    def test_ineligible_middle_sketch_or_pad_vertex_refuses_whole_replacement(self):
        revision = changed_source(self.parts)
        for mode in ('lost-middle-edge', 'suppressed-middle', 'lost-pad-point', 'authored-first-point'):
            with self.subTest(mode=mode):
                graph, key, datums, sketches, _, _, kept = three_sketches(
                    self.parts, bad_penultimate=mode == 'lost-middle-edge', extra_vertex=False)
                first, middle, last = sketches
                self.assertFalse(graph.link_issues)
                if mode == 'suppressed-middle':
                    graph = graph.with_suppression([middle.id], True)
                elif mode == 'lost-pad-point':
                    original = graph.feature_step(last.id)
                    discarded = graph.body_names[key][1]
                    extra, _ = projected_vertex(graph, discarded, datums[0].id, 1, source_id=key)
                    graph.edit(last.id, parameters={**original.parameters, 'links': [*original.parameters['links'], extra]})
                elif mode == 'authored-first-point':
                    # An unsupported earlier consumer cannot be smuggled in
                    # by a still-valid terminal pad and its retained links.
                    original = graph.feature_step(first.id)
                    points = {'local': [17., 4.]}
                    graph = graph.replacing(replace(original, parameters={**original.parameters, 'points': points}))
                self.assertFalse(graph.link_issues)
                baseline = graph.to_data()
                self.assertIsNone(independent_suffix(graph, graph.feature_step(key), {kept}))
                with self.assertRaisesRegex(ValueError, 'no dependents'):
                    prepare_external_replacement(graph, key, revision)
                self.assertEqual(graph.to_data(), baseline)

    def test_russian_native_review_preserves_every_sketch_and_final_pad_in_one_undo(self):
        graph, key, _, sketches, pad, _, _ = three_sketches(self.parts)
        review = ExternalPartialStockSuffixTest()
        review.parts = self.parts
        self.addCleanup(review.doCleanups)
        updated = review._check_russian_replacement_review(graph, 5, key=key)
        for sketch in sketches:
            self.assertExactSketch(graph, updated, sketch.id)
        self.assertEqual(updated.latest_solid_id, pad.id)
        self.assertAlmostEqual(updated.results[pad.id].solids()[-1].volume, 24., places=8)
