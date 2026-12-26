"""Partial replacement keeps exact external projections on a fixed earlier datum."""

from unittest import TestCase

from test_external_compatible_replacement import ExternalExactReplacementTest
from test_external_component_reference import save
from test_external_partial_stock_suffix import ExternalPartialStockSuffixTest, changed_source
from test_external_retained_face_pad import projected_pad
from test_external_retained_projection import projected_edges
from UI.model.external_component import prepare_external_insert, prepare_external_replacement
from UI.model.external_replacement_stock_suffix import independent_suffix, verify_suffix
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot


def root_design(parts, with_stock):
    datum = Feature.create('Original fixed sketch plane', 'datum_plane', {
        'origin': [12., -4., 20.], 'x_dir': [1., 2., 0.], 'normal': [0., 0., 1.],
    })
    prefix = [datum, parts.neighbor] if with_stock else [datum]
    graph, key = prepare_external_insert(FeatureGraph(prefix), parts.old, (0, 30, 0), (0, 0, 90))
    retained = graph.body_names[key][-1]
    if with_stock:
        stock = graph.body_names[key][0]
        move = Feature.create('Translate only original stock', 'move', {
            'translation': [4., 3., 1.], 'body_targets': [stock],
        }, key)
        graph = graph.inserting(len(graph.features), [move])
    return graph, key, datum, retained


class ExternalReplacementPrefixDatumTest(TestCase):
    def setUp(self):
        self.parts = ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def test_root_retained_edge_uses_preexisting_native_plane_in_both_reference_frames(self):
        revision = changed_source(self.parts)
        for local in (False, True):
            with self.subTest(local=local):
                graph, key, datum, retained = root_design(self.parts, False)
                sketch = projected_edges(graph, [retained], local_frame=local, datum=datum)
                graph = graph.inserting(len(graph.features), [sketch])
                self.assertEqual(graph.features[-2].id, key)
                self.assertIsNone(graph.feature_step(key).input_id)
                self.assertEqual(feature_dependencies(graph.feature_step(sketch.id)), {key, datum.id})
                saved = graph.feature_step(key)
                plan = independent_suffix(graph, saved, {retained})
                self.assertIsNotNone(plan)
                self.assertEqual(plan.prefix_datums, (datum.id,))
                self.assertEqual(len(plan.steps), 1)
                baseline = graph.to_data()
                candidate = prepare_external_replacement(graph, key, revision)
                self.assertTrue(verify_suffix(graph, candidate, saved, plan, {retained}))
                self.assertEqual(graph.to_data(), baseline)
                self.assertIs(candidate.results[datum.id], graph.results[datum.id])
                self.assertEqual(candidate.feature_step(sketch.id), graph.feature_step(sketch.id))
                self.assertFalse(candidate.link_issues)
                (old_name, before), = graph.results[sketch.id].linked_edges
                (new_name, after), = candidate.results[sketch.id].linked_edges
                self.assertEqual(new_name, old_name)
                for t in (0., .18, .52, .87, 1.):
                    self.assertLess((before.position_at(t) - after.position_at(t)).length, 1.e-8)
                unrelated_rebuild = FeatureGraph(candidate.features)
                self.assertEqual(unrelated_rebuild.results[datum.id].location, graph.results[datum.id].location)
                self.assertIsNot(unrelated_rebuild.results[datum.id], graph.results[datum.id])
                self.assertFalse(verify_suffix(graph, unrelated_rebuild, saved, plan, {retained}))

    def test_face_projection_pad_and_later_stock_move_keep_preexisting_plane_and_reopen_offline(self):
        graph, key, datum, retained = root_design(self.parts, True)
        move = graph.feature_step(graph.latest_solid_id)
        graph, sketch, pad = projected_pad(self.parts, assembly=graph, datum=datum)
        revised = changed_source(self.parts)
        candidate = prepare_external_replacement(graph, key, revised)
        self.assertIs(candidate.results[datum.id], graph.results[datum.id])
        self.assertEqual(candidate.features[-3:], graph.features[-3:])
        self.assertEqual(tuple(step.id for step in candidate.features[-3:]), (move.id, sketch.id, pad.id))
        self.assertEqual(candidate.latest_solid_id, pad.id)
        self.assertEqual(candidate.body_names[pad.id][-1], graph.body_names[pad.id][-1])
        self.assertEqual(candidate.body_names[move.id][1], retained)
        for model in (graph, candidate):
            self.assertFalse(model.link_issues)
            self.assertAlmostEqual(model.results[pad.id].solids()[-1].volume, 24., places=8)
            stock_center = model.results[pad.id].solids()[0].center()
            self.assertEqual(tuple(round(n, 8) for n in stock_center), (54., 3., 1.))
        path = self.parts.directory / 'fixed-prefix-pad.fcad'
        save(path, candidate)
        (self.parts.directory / revised.basename).unlink()
        reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), candidate.to_data())
        self.assertEqual(reopened.results[datum.id].location, graph.results[datum.id].location)
        self.assertFalse(reopened.link_issues)

    def test_earlier_derived_datum_is_not_assumed_static_even_if_projection_is_healthy(self):
        parts = self.parts
        root = FeatureGraph([parts.neighbor])
        body = root.results[parts.neighbor.id]
        cap = next(i for i, face in enumerate(body.faces()) if face.normal_at().Z > .99)
        reference = make_reference(parts.neighbor.id, body, 'face', cap, root.body_names[parts.neighbor.id])
        plane = Feature.create('Dependent fixed-looking plane', 'datum_plane', {'face': reference}, parts.neighbor.id)
        root = root.inserting(1, [plane])
        graph, key = prepare_external_insert(root, parts.old, (0, 30, 0), (0, 0, 90))
        retained = graph.body_names[key][-1]
        sketch = projected_edges(graph, [retained], datum=plane)
        before = graph.inserting(len(graph.features), [sketch])
        self.assertTrue(before.feature_precedes(plane.id, key))
        self.assertEqual(feature_dependencies(plane), {parts.neighbor.id})
        self.assertFalse(before.link_issues)
        self.assertEqual(len(before.results[sketch.id].linked_edges), 1)
        baseline = before.to_data()
        self.assertIsNone(independent_suffix(before, before.feature_step(key), {retained}))
        with self.assertRaisesRegex(ValueError, 'no dependents'):
            prepare_external_replacement(before, key, changed_source(parts))
        self.assertEqual(before.to_data(), baseline)

    def test_russian_native_review_applies_retained_edge_on_earlier_root_plane_and_undoes(self):
        graph, key, datum, retained = root_design(self.parts, False)
        sketch = projected_edges(graph, [retained], local_frame=True, datum=datum)
        before = graph.inserting(len(graph.features), [sketch])
        review = ExternalPartialStockSuffixTest()
        review.parts = self.parts
        self.addCleanup(review.doCleanups)
        accepted = review._check_russian_replacement_review(before, 1, key=key)
        self.assertIs(accepted.results[datum.id], before.results[datum.id])
        self.assertEqual(accepted.feature_step(sketch.id), before.feature_step(sketch.id))
        self.assertFalse(accepted.link_issues)
