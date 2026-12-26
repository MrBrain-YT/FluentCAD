"""Partial external replacement proves retained vertex projections without fallback."""
from unittest import TestCase

from test_external_compatible_replacement import ExternalExactReplacementTest
from test_external_component_reference import save
from test_external_partial_stock_suffix import ExternalPartialStockSuffixTest, changed_source
from test_external_replacement_prefix_datum import root_design
from test_external_retained_projection import projected_edges
from UI.model.external_component import (
    PRESERVED_EXTERNAL_MEMBERS, _replace_active, _terminal_replacement_placement,
    prepare_external_replacement,
)
from UI.model.external_replacement_stock_suffix import independent_suffix, verify_suffix
from UI.model.feature_graph import Feature
from UI.model.geometry_references import resolve_reference
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot


def projected_vertex(model, body_id, frame_id, point_index, *, source_id=None):
    source_id = source_id or model.latest_solid_id
    source = model.results[source_id]
    names = model.body_names[source_id]
    owner = source.solids()[names.index(body_id)]
    vertex = owner.vertices()[point_index]
    index = next(i for i, current in enumerate(source.vertices()) if current.is_same(vertex))
    plane = model.results[frame_id]
    link, witness = make_sketch_link('project', 'vertex', source_id, source, index, names, plane)
    return link, witness.points[0]


def terminal_sketch(model, frame, links):
    sketch = Feature.create('Live projections of external geometry', 'planar_sketch',
                            {'entities': [], 'links': list(links)}, frame.id)
    return model.inserting(len(model.features), [sketch]), sketch


class ExternalRetainedVerticesTest(TestCase):
    def setUp(self):
        self.parts = ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def assertProjectedVertex(self, model, link, plane, point):
        source_id = link['source_id']
        source, names = model.results[source_id], model.body_names[source_id]
        reference = link['reference']
        index = resolve_reference(reference, source, source_id, tolerance=1.e-6, body_names=names)
        vertex = source.vertices()[index]
        owner = source.solids()[names.index(reference['body_id'])]
        self.assertEqual(sum(vertex.is_same(owned) for owned in owner.vertices()), 1)
        local = plane.to_local_coords(vertex.center())
        self.assertGreater(abs(local.Z), 1.)
        self.assertLess((point - plane.from_local_coords((local.X, local.Y, 0.))).length, 1.e-8)

    def test_root_only_vertex_has_live_body_local_reference_and_reopens_without_source(self):
        graph, key, datum, kept = root_design(self.parts, False)
        link, expected = projected_vertex(graph, kept, datum.id, 0)
        before, sketch = terminal_sketch(graph, datum, [link])
        baseline = before.to_data()
        self.assertEqual(link['reference']['version'], 3)
        self.assertIs(link['reference']['body_frame'], True)
        self.assertIs(link['reference']['track_survivors'], False)
        self.assertEqual(link['reference']['body_id'], kept)
        revised = changed_source(self.parts)
        candidate = prepare_external_replacement(before, key, revised)
        self.assertIs(candidate.results[datum.id], before.results[datum.id])
        self.assertEqual(candidate.feature_step(sketch.id), before.feature_step(sketch.id))
        self.assertEqual(before.to_data(), baseline)
        self.assertFalse(candidate.link_issues)
        self.assertFalse(candidate.results[sketch.id].linked_edges)
        self.assertFalse(candidate.results[sketch.id].profiles)
        point, = candidate.results[sketch.id].linked_points
        self.assertLess((point - expected).length, 1.e-8)
        self.assertProjectedVertex(candidate, link, candidate.results[datum.id], point)
        path = self.parts.directory / 'retained-vertex-offline.fcad'
        save(path, candidate)
        (self.parts.directory / revised.basename).unlink()
        reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), candidate.to_data())
        reopened_point, = reopened.results[sketch.id].linked_points
        self.assertFalse(reopened.link_issues)
        self.assertProjectedVertex(reopened, link, reopened.results[datum.id], reopened_point)

    def test_mixed_edges_and_multiple_distinct_vertices_keep_recipe_order_after_stock_move(self):
        graph, key, datum, kept = root_design(self.parts, True)
        edge, = projected_edges(graph, [kept], datum=datum).parameters['links']
        first, a = projected_vertex(graph, kept, datum.id, 0, source_id=key)
        candidates = [projected_vertex(graph, kept, datum.id, i) for i in range(1, 8)]
        second, b = next((link, point) for link, point in candidates if (a - point).length > 1.)
        self.assertNotEqual(first['source_id'], second['source_id'])
        before, sketch = terminal_sketch(graph, datum, [first, edge, second])
        saved = before.feature_step(key)
        plan = independent_suffix(before, saved, {kept})
        self.assertIsNotNone(plan)
        self.assertEqual(tuple(row[0] for row in plan.projections[0].vertices), (first['id'], second['id']))
        self.assertEqual(tuple(row[0] for row in plan.projections[0].links), (f"{edge['id']}:link",))
        result = prepare_external_replacement(before, key, changed_source(self.parts))
        self.assertTrue(verify_suffix(before, result, saved, plan, {kept}))
        self.assertEqual(result.latest_solid_id, before.latest_solid_id)
        self.assertIs(result.results[datum.id], before.results[datum.id])
        self.assertFalse(result.link_issues)
        self.assertEqual(result.feature_step(sketch.id), before.feature_step(sketch.id))
        points = result.results[sketch.id].linked_points
        for link, expected, actual in zip((first, second), (a, b), points, strict=True):
            self.assertLess((actual - expected).length, 1.e-8)
            self.assertProjectedVertex(result, link, result.results[datum.id], actual)
        (_, old), = before.results[sketch.id].linked_edges
        (name, new), = result.results[sketch.id].linked_edges
        self.assertEqual(name, f"{edge['id']}:link")
        for t in (0., .4, 1.):
            self.assertLess((old.position_at(t) - new.position_at(t)).length, 1.e-8)

    def test_removed_vertex_keeps_cached_position_but_cannot_be_approved_alongside_live_edge(self):
        graph, key, datum, kept = root_design(self.parts, False)
        discarded = next(body for body in graph.body_names[key] if body != kept)
        link, old_point = projected_vertex(graph, discarded, datum.id, 0)
        edge, = projected_edges(graph, [kept], datum=datum).parameters['links']
        before, sketch = terminal_sketch(graph, datum, [edge, link])
        baseline = before.to_data()
        revised = changed_source(self.parts)
        saved = before.feature_step(key)
        aliases, retained = _terminal_replacement_placement(saved, revised)
        self.assertEqual(retained, {kept})
        unsafe = _replace_active(before, saved, {
            **saved.parameters, **revised.parameters(), PRESERVED_EXTERNAL_MEMBERS: aliases,
        })
        same_point, = unsafe.results[sketch.id].linked_points
        self.assertLess((same_point - old_point).length, 1.e-8)
        self.assertIn(link['id'], unsafe.link_issues[sketch.id])
        self.assertIsNone(independent_suffix(before, saved, retained))
        with self.assertRaisesRegex(ValueError, 'no dependents'):
            prepare_external_replacement(before, key, revised)
        self.assertEqual(before.to_data(), baseline)

    def test_russian_native_review_applies_mixed_edge_and_vertex_as_one_undo(self):
        graph, key, datum, kept = root_design(self.parts, False)
        vertex, expected = projected_vertex(graph, kept, datum.id, 2)
        edge, = projected_edges(graph, [kept], datum=datum).parameters['links']
        before, sketch = terminal_sketch(graph, datum, [vertex, edge])
        review = ExternalPartialStockSuffixTest()
        review.parts = self.parts
        self.addCleanup(review.doCleanups)
        outcome = review._check_russian_replacement_review(before, 1, key=key)
        point, = outcome.results[sketch.id].linked_points
        self.assertLess((point - expected).length, 1.e-8)
        self.assertProjectedVertex(outcome, vertex, outcome.results[datum.id], point)
        self.assertEqual(outcome.results[sketch.id].linked_edges[0][0], f"{edge['id']}:link")
