"""Partial external replacement must never mistake cached edges for live links."""
from dataclasses import replace
from unittest import TestCase

import build123d as cad

import test_external_compatible_replacement as fixture
from test_external_component_reference import save
from test_external_partial_stock_suffix import changed_source, extended_assembly
from UI.model.external_component import (
    PRESERVED_EXTERNAL_MEMBERS,
    _replace_active,
    _terminal_replacement_placement,
    prepare_external_replacement,
)
from UI.model.external_replacement_stock_suffix import independent_suffix, verify_suffix
from UI.model.feature_graph import Feature
from UI.model.geometry_references import make_reference
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot


def projected_edges(graph, body_ids, *, local_frame=False, datum=None):
    datum = graph.features[-1] if datum is None else datum
    source_id = graph.latest_solid_id
    source = graph.latest_solid
    names = graph.body_names[source_id]
    links = []
    for body_id in body_ids:
        body = source.solids()[names.index(body_id)]
        edge = next(item for item in body.edges() if abs(item.tangent_at(.5).Z) < .01)
        index = next(i for i, item in enumerate(source.edges()) if item.is_same(edge))
        link, _ = make_sketch_link("project", "edge", source_id, source, index, names, graph.results[datum.id])
        if local_frame:
            link["reference"] = make_reference(source_id, source, "edge", index, names, body_frame=True)
        if link["reference"]["body_id"] != body_id:
            raise AssertionError("Fixture selected a different body.")
        links.append(link)
    return Feature.create("Projected external edges", "planar_sketch", {"entities": [], "links": links}, datum.id)


class ExternalRetainedProjectionTest(TestCase):
    def setUp(self):
        self.parts = fixture.ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()
        self.base = extended_assembly(self.parts)
        self.revision = changed_source(self.parts)

    def test_exact_retained_projected_edge_stays_live_in_both_supported_reference_frames(self):
        case = self.parts
        for local in (False, True):
            with self.subTest(local=local):
                step = projected_edges(self.base, [case.ids[2]], local_frame=local)
                graph = self.base.inserting(len(self.base.features), [step])
                snapshot = graph.to_data()
                candidate = prepare_external_replacement(graph, case.key, self.revision)
                self.assertEqual(graph.to_data(), snapshot)
                self.assertEqual(candidate.link_issues, {})
                self.assertEqual(candidate.feature_step(step.id), graph.feature_step(step.id))
                self.assertEqual(candidate.latest_solid_id, graph.latest_solid_id)
                self.assertEqual(candidate.results[step.id].profile_keys, graph.results[step.id].profile_keys)
                ((old_id, old_edge),) = graph.results[step.id].linked_edges
                ((new_id, new_edge),) = candidate.results[step.id].linked_edges
                self.assertEqual(old_id, new_id)
                self.assertEqual(new_edge.geom_type, cad.GeomType.LINE)
                for t in (0., .2, .5, .8, 1.):
                    self.assertLess((old_edge.position_at(t) - new_edge.position_at(t)).length, 1.e-8)
                archive = case.directory / f"Live projected edge {local}.fcad"
                save(archive, candidate)
                reopened = load_snapshot(archive, include_feature_graph=True)[-1]
                self.assertEqual(reopened.to_data(), candidate.to_data())
                self.assertFalse(reopened.link_issues)
                self.assertIsNotNone(independent_suffix(reopened, reopened.feature_step(case.key), {case.ids[2]}))

    def test_removed_source_may_leave_fallback_but_cannot_be_approved_as_live(self):
        case = self.parts
        step = projected_edges(self.base, [case.ids[1]])
        graph = self.base.inserting(len(self.base.features), [step])
        saved = graph.feature_step(case.key)
        aliases, retained = _terminal_replacement_placement(saved, self.revision)
        unsafe = _replace_active(graph, saved, {
            **saved.parameters, **self.revision.parameters(), PRESERVED_EXTERNAL_MEMBERS: aliases,
        })
        self.assertFalse(graph.link_issues)
        self.assertEqual(len(unsafe.results[step.id].linked_edges), 1)
        self.assertIn(step.parameters["links"][0]["id"], unsafe.link_issues[step.id])
        self.assertIsNone(independent_suffix(graph, saved, retained))
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, "no dependents"):
            prepare_external_replacement(graph, case.key, self.revision)
        self.assertEqual(graph.to_data(), before)

    def test_mixed_stock_and_retained_projection_fails_closed_even_when_both_are_live(self):
        case = self.parts
        step = projected_edges(self.base, [case.ids[0], case.ids[2]])
        graph = self.base.inserting(len(self.base.features), [step])
        self.assertFalse(graph.link_issues)
        self.assertEqual(len(graph.results[step.id].linked_edges), 2)
        with self.assertRaisesRegex(ValueError, "no dependents"):
            prepare_external_replacement(graph, case.key, self.revision)

    def test_mixed_literal_geometry_or_subsequent_undocumented_consumers_stay_ineligible(self):
        case = self.parts
        step = projected_edges(self.base, [case.ids[2]])
        graph = self.base.inserting(len(self.base.features), [step])
        saved = graph.feature_step(case.key)
        self.assertIsNotNone(independent_suffix(graph, saved, {case.ids[2]}))
        # Classification must not grandfather even an otherwise harmless datum
        # after this narrowly bounded terminal-sketch route.
        datum = Feature.create("Following world datum", "datum_plane", {"origin": [0., 0., 5.]})
        trailing = graph.inserting(len(graph.features), [datum])
        self.assertIsNone(independent_suffix(trailing, saved, {case.ids[2]}))
        compound = replace(step, parameters={
            **step.parameters, "points": {"a": [0., 0.], "b": [6., 1.]},
            "entities": [{"type": "line", "points": ["a", "b"]}],
        })
        unsupported = graph.replacing(compound)
        self.assertIsNone(independent_suffix(unsupported, saved, {case.ids[2]}))
        for rejected in (trailing, unsupported):
            with self.assertRaisesRegex(ValueError, "no dependents"):
                prepare_external_replacement(rejected, case.key, self.revision)

    def test_projection_witness_rejects_changed_projected_sketch_even_with_same_solid_result(self):
        case = self.parts
        step = projected_edges(self.base, [case.ids[2]])
        graph = self.base.inserting(len(self.base.features), [step])
        saved = graph.feature_step(case.key)
        retained = {case.ids[2]}
        proof = independent_suffix(graph, saved, retained)
        candidate = prepare_external_replacement(graph, case.key, self.revision)
        self.assertTrue(verify_suffix(graph, candidate, saved, proof, retained))
        changed = replace(step, parameters={"entities": [], "links": []})
        impostor = candidate.replacing(changed)
        self.assertEqual(impostor.latest_solid_id, candidate.latest_solid_id)
        self.assertFalse(verify_suffix(graph, impostor, saved, proof, retained))
