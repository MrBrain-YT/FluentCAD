"""Partial external replacement with a native construction point on an exact member."""
from copy import deepcopy
from dataclasses import replace
from unittest import TestCase

import build123d as cad

import test_external_compatible_replacement as fixture
import test_external_partial_stock_suffix as stock
from test_external_component_reference import save
from test_external_replacement_prefix_datum import root_design
from UI.model.external_component import external_member_ids, prepare_external_replacement
from UI.model.external_replacement_stock_suffix import independent_suffix, verify_suffix
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot


def point_on_vertex(graph, source, member):
    shape = graph.results[source]
    names = graph.body_names[source]
    solid = shape.solids()[names.index(member)]
    vertex = max(solid.vertices(), key=lambda item: (item.center().Y, item.center().Z, item.center().X))
    index = next(i for i, item in enumerate(shape.vertices()) if item.is_same(vertex))
    reference = make_reference(source, shape, 'vertex', index, names, body_frame=True)
    return Feature.create('Точка на вершине детали', 'datum_point',
                          {'method': 'point', 'references': [reference]}), tuple(vertex.center())


class RetainedVertexDatumTest(TestCase):
    def setUp(self):
        self.parts = fixture.ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def test_root_point_keeps_exact_world_position_dependency_and_reopens_offline(self):
        graph, key, _, member = root_design(self.parts, False)
        point, expected = point_on_vertex(graph, key, member)
        graph = graph.inserting(len(graph.features), [point])
        self.assertIsNone(graph.feature_step(key).input_id)
        self.assertNotEqual(expected, (0., 0., 0.))
        self.assertEqual(feature_dependencies(point), {key})
        original = graph.to_data()
        saved = graph.feature_step(key)
        plan = independent_suffix(graph, saved, {member})
        self.assertIsNotNone(plan)
        self.assertEqual([(p.source_id, p.member_id, p.xyz) for p in plan.retained_points],
                         [(key, member, expected)])
        revised = stock.changed_source(self.parts)
        candidate = prepare_external_replacement(graph, key, revised)
        self.assertEqual(external_member_ids(candidate.feature_step(key))[0], member)
        self.assertTrue(verify_suffix(graph, candidate, saved, plan, {member}))
        self.assertEqual(candidate.feature_step(point.id), point)
        self.assertEqual(tuple(candidate.results[point.id]), expected)
        self.assertEqual(candidate.latest_solid_id, key)
        self.assertEqual(graph.to_data(), original)
        path = self.parts.directory / 'retained-vertex-point.fcad'
        save(path, candidate)
        (self.parts.directory / revised.basename).unlink()
        reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), candidate.to_data())
        self.assertEqual(tuple(reopened.results[point.id]), expected)
        self.assertFalse(reopened.link_issues)

    def test_point_after_verified_stock_move_is_not_rewritten_to_the_external_step(self):
        parts = self.parts
        before = parts.original_assembly
        source = before.latest_solid_id
        self.assertEqual(source, parts.move.id)
        point, expected = point_on_vertex(before, source, parts.ids[2])
        graph = before.inserting(len(before.features), [point])
        updated = prepare_external_replacement(graph, parts.key, stock.changed_source(parts))
        self.assertEqual(updated.features[-3:], graph.features[-3:])
        self.assertEqual(feature_dependencies(updated.feature_step(point.id)), {source})
        self.assertEqual(tuple(updated.results[point.id]), expected)
        self.assertEqual(updated.latest_solid_id, source)
        self.assertAlmostEqual(updated.results[source].solids()[0].center().X, 54.)
        self.assertFalse(updated.link_issues)
        saved = graph.feature_step(parts.key)
        plan = independent_suffix(graph, saved, {parts.ids[2]})
        updated.results[point.id] = cad.Vector(*expected) + cad.Vector(0, 0, 1.e-6)
        self.assertFalse(verify_suffix(graph, updated, saved, plan, {parts.ids[2]}))

    def test_same_model_refuses_changed_member_a_noncanonical_vertex_and_other_point_recipes(self):
        graph, key, _, member = root_design(self.parts, False)
        saved = graph.feature_step(key)
        exact, xyz = point_on_vertex(graph, key, member)
        foreign, _ = point_on_vertex(graph, key, graph.body_names[key][0])
        forged_args = deepcopy(exact.parameters)
        forged_args['references'][0]['local']['center'][0] += 1.e-9
        forged = replace(exact, parameters=forged_args)
        literal = replace(exact, parameters={'method': 'point', 'references': [
            {'kind': 'coordinates', 'point': list(xyz)}]})
        extra = Feature.create('Second construction point', exact.kind, exact.parameters)
        revised = stock.changed_source(self.parts)
        for label, steps in (('changed member', [foreign]), ('forged coordinate', [forged]),
                             ('literal point', [literal]), ('two points', [exact, extra])):
            with self.subTest(label=label):
                old = graph.inserting(len(graph.features), steps)
                self.assertFalse(old.link_issues)
                self.assertTrue(all(step.id in old.results for step in steps))
                initial = old.to_data()
                self.assertIsNone(independent_suffix(old, saved, {member}))
                with self.assertRaisesRegex(ValueError, 'no dependents'):
                    prepare_external_replacement(old, key, revised)
                self.assertEqual(old.to_data(), initial)

    def test_russian_replacement_review_preserves_model_point_and_undoes(self):
        graph, key, _, member = root_design(self.parts, False)
        point, expected = point_on_vertex(graph, key, member)
        before = graph.inserting(len(graph.features), [point])
        review = stock.ExternalPartialStockSuffixTest()
        review.parts = self.parts
        self.addCleanup(review.doCleanups)
        after = review._check_russian_replacement_review(before, 1, key=key)
        self.assertEqual(after.feature_step(point.id), point)
        self.assertEqual(tuple(after.results[point.id]), expected)
        self.assertFalse(after.link_issues)
