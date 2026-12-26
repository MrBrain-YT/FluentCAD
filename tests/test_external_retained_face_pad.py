"""Preserve a pinned closed retained-face projection and its separate exact pad."""
from dataclasses import replace
from unittest import TestCase

import build123d as cad

import test_external_compatible_replacement as fixture
from test_external_component_reference import save
from test_external_partial_stock_suffix import changed_source, extended_assembly
from UI.model.external_component import prepare_external_replacement
from UI.model.external_replacement_stock_suffix import (
    _exact_shape_without_display_mesh,
    independent_suffix,
)
from UI.model.feature_graph import Feature
from UI.model.sketch_links import make_sketch_link
from UI.model.snapshot import load_snapshot


def projected_pad(case, *, member=2, distance=2., base_id=None, assembly=None, datum=None):
    graph = extended_assembly(case) if assembly is None else assembly
    latest = graph.latest_solid_id
    source = graph.latest_solid
    names = graph.body_names[latest]
    body = source.solids()[member]
    face = next(face for face in body.faces() if face.normal_at().Z > .99)
    index = next(i for i, item in enumerate(source.faces()) if item.is_same(face))
    lifted = datum
    if lifted is None:
        lifted = Feature.create("Lifted static datum", "datum_plane", {"origin": [0., 0., 20.]})
        graph = graph.inserting(len(graph.features), [lifted])
    link, _ = make_sketch_link("project", "face", latest, source, index, names, graph.results[lifted.id])
    if link["reference"]["body_id"] != names[member]:
        raise AssertionError("Fixture picked a different body.")
    sketch = Feature.create("Closed projection of an external face", "planar_sketch",
                            {"entities": [], "links": [link]}, lifted.id)
    graph = graph.inserting(len(graph.features), [sketch])
    profile, = graph.results[sketch.id].profile_keys
    pad = Feature.create("Independent projected pad", "extrude", {
        "distance": distance, "profile_index": 0, "profile_key": profile, "operation": "new_body",
        "base_id": latest if base_id is None else base_id,
    }, sketch.id)
    return graph.inserting(len(graph.features), [pad]), sketch, pad


class ExternalRetainedFacePadTest(TestCase):
    def setUp(self):
        self.parts = fixture.ExternalExactReplacementTest()
        self.addCleanup(self.parts.doCleanups)
        self.parts.setUp()

    def test_exact_profile_and_pad_preserve_stock_and_retained_ids_and_reopen_offline(self):
        case = self.parts
        before, sketch, pad = projected_pad(case)
        snapshot = before.to_data()
        revision = changed_source(case)
        candidate = prepare_external_replacement(before, case.key, revision)
        self.assertEqual(before.to_data(), snapshot)
        self.assertEqual(candidate.features[-7:], before.features[-7:])
        self.assertFalse(candidate.link_issues)
        self.assertFalse(candidate.blocked)
        self.assertEqual(candidate.latest_solid_id, pad.id)
        self.assertEqual(candidate.results[sketch.id].profile_keys, before.results[sketch.id].profile_keys)
        self.assertEqual(len(candidate.results[sketch.id].linked_edges), 4)
        self.assertEqual(candidate.body_names[pad.id][-1], before.body_names[pad.id][-1])
        self.assertIn(case.ids[2], candidate.body_names[pad.id])
        self.assertNotIn(case.ids[1], candidate.body_names[pad.id])
        old_pad, new_pad = before.results[pad.id].solids()[-1], candidate.results[pad.id].solids()[-1]
        self.assertEqual(_exact_shape_without_display_mesh(old_pad), _exact_shape_without_display_mesh(new_pad))
        self.assertAlmostEqual(new_pad.volume, 24.)
        self.assertAlmostEqual(new_pad.bounding_box().min.Z, 20.)
        self.assertAlmostEqual(new_pad.bounding_box().max.Z, 22.)
        for graph in (before, candidate):
            earlier = graph.results[pad.parameters["base_id"]].solids()
            for a, b in zip(earlier, graph.results[pad.id].solids()[:-1], strict=True):
                self.assertTrue(a.is_same(b))
        path = case.directory / "Retained face and new body.fcad"
        save(path, candidate)
        (case.directory / revision.basename).unlink()
        reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), candidate.to_data())
        self.assertFalse(reopened.link_issues)
        self.assertEqual(reopened.body_names[pad.id], candidate.body_names[pad.id])
        self.assertTrue(all(edge.geom_type == cad.GeomType.LINE for _, edge in reopened.results[sketch.id].linked_edges))
        self.assertAlmostEqual(reopened.results[pad.id].solids()[-1].volume, 24.)

    def test_negative_literal_pad_depth_keeps_the_same_exact_world_solid(self):
        case = self.parts
        before, _, pad = projected_pad(case, distance=-2.)
        candidate = prepare_external_replacement(before, case.key, changed_source(case))
        first = before.results[pad.id].solids()[-1]
        after = candidate.results[pad.id].solids()[-1]
        self.assertEqual(_exact_shape_without_display_mesh(first), _exact_shape_without_display_mesh(after))
        self.assertAlmostEqual(after.bounding_box().min.Z, 18.)
        self.assertAlmostEqual(after.bounding_box().max.Z, 20.)

    def test_stale_explicit_base_can_keep_every_name_and_pad_but_moves_stock_back(self):
        case = self.parts
        baseline, _, current = projected_pad(case)
        stale = baseline.replacing(replace(current, parameters={**current.parameters, "base_id": case.key}))
        self.assertFalse(stale.link_issues)
        self.assertEqual(stale.body_names[current.id], baseline.body_names[current.id])
        lhs, rhs = baseline.results[current.id].solids(), stale.results[current.id].solids()
        self.assertEqual(_exact_shape_without_display_mesh(lhs[-1]), _exact_shape_without_display_mesh(rhs[-1]))
        self.assertGreater((lhs[0].center() - rhs[0].center()).length, 2.)
        with self.assertRaisesRegex(ValueError, "no dependents"):
            prepare_external_replacement(stale, case.key, changed_source(case))

    def test_missing_face_anchor_is_not_proof_of_a_complete_live_boundary(self):
        case = self.parts
        graph, sketch, _ = projected_pad(case)
        live = graph.feature_step(sketch.id)
        link = live.parameters["links"][0]
        self.assertEqual(len(link["anchors"]), 4)
        datum = graph.feature_step(sketch.input_id)
        malformed = replace(live, parameters={
            **live.parameters, "links": [{**link, "anchors": link["anchors"][:-1]}],
        })
        sketch_only = graph.inserting(len(graph.features), [
            Feature.create("New carrier beyond pad", "datum_plane", {"origin": [0., 0., 30.]}),
        ])
        self.assertEqual(sketch_only.results[datum.id].location, graph.results[datum.id].location)
        self.assertIsNone(independent_suffix(sketch_only, sketch_only.feature_step(case.key), {case.ids[2]}))
        # Verify the witness directly: fallback edges may remain drawable after
        # removing an anchor, but do not establish that the full face was pinned.
        from UI.model.external_replacement_face_pad import retained_face_pad

        pad = graph.features[-1]
        base = pad.parameters["base_id"]
        args = {case.ids[2]}, {base}, {datum.id}, base
        self.assertIsNotNone(retained_face_pad(graph, live, pad, *args))
        self.assertIsNone(retained_face_pad(graph, malformed, pad, *args))

    def test_removed_face_and_formula_pad_are_not_admitted(self):
        case = self.parts
        removed, _, _ = projected_pad(case, member=1)
        baseline, _, pad = projected_pad(case)
        formula = baseline.replacing(replace(pad, parameters={**pad.parameters, "distance": "2 mm"}))
        revision = changed_source(case)
        for graph in (removed, formula):
            with self.subTest(step=graph.features[-1].parameters):
                snapshot = graph.to_data()
                self.assertFalse(graph.link_issues)
                with self.assertRaisesRegex(ValueError, "no dependents"):
                    prepare_external_replacement(graph, case.key, revision)
                self.assertEqual(graph.to_data(), snapshot)
