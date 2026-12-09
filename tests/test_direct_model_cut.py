"""Converting a timeline prefix must not discard live suffix dependencies."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.direct_model_cut import analyze_direct_model_cut, convert_to_direct_model
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


class DirectModelCutTest(unittest.TestCase):
    def setUp(self):
        self.base = Feature.create('Base', 'primitive', {'type': 'box', 'dimensions': [4., 5., 6.]})
        self.middle = Feature.create('Middle', 'move', {'translation': [1., 0., 0.]}, self.base.id)

    def test_keeps_the_chosen_boundary_and_suffix_identity_without_changing_the_graph(self):
        tail = Feature.create('Tail', 'move', {'translation': [0., 2., 0.]}, self.middle.id)
        graph = FeatureGraph([self.base, self.middle, tail])
        before = graph.to_data()
        plan = analyze_direct_model_cut(graph, self.middle.id)
        self.assertTrue(plan.can_convert)
        self.assertEqual(plan.boundary.id, self.middle.id)
        self.assertEqual([feature.id for feature in plan.removed], [self.base.id])
        self.assertEqual([feature.id for feature in plan.retained], [tail.id])
        self.assertEqual(graph.to_data(), before)

    def test_direct_suffix_dependency_on_a_removed_feature_blocks_even_when_suppressed(self):
        old = Feature.create('Old source', 'move', {'translation': [0., 2., 0.]}, self.base.id)
        tail = Feature(old.id, old.name, old.kind, old.parameters, old.input_id, True)
        graph = FeatureGraph([self.base, self.middle, tail])
        plan = analyze_direct_model_cut(graph, self.middle.id)
        self.assertFalse(plan.can_convert)
        self.assertEqual(plan.blockers[0].owner_id, tail.id)
        self.assertEqual(plan.blockers[0].required_ids, (self.base.id,))

    def test_frozen_candidate_preserves_body_names_and_future_parameter_edits(self):
        tail = Feature.create('Tail', 'move', {'translation': [0., 'shift', 0.]}, self.middle.id)
        graph = FeatureGraph([self.base, self.middle, tail], {'shift': '2'})
        previous = graph.to_data()
        candidate = convert_to_direct_model(graph, self.middle.id)
        self.assertEqual(graph.to_data(), previous)
        self.assertEqual([(item.id, item.kind) for item in candidate.features],
                         [(self.middle.id, 'frozen_body'), (tail.id, 'move')])
        self.assertEqual(candidate.body_names[tail.id], graph.body_names[tail.id])
        self.assertAlmostEqual(candidate.latest_solid.volume, graph.latest_solid.volume)
        candidate.set_parameters({'shift': '6'})
        self.assertAlmostEqual(candidate.latest_solid.center().Y, 6.)

    def test_two_body_roundtrip_preserves_id_selection_after_decoding_brep(self):
        from UI.model.body_visibility import resolve_solid_body_reference
        second = Feature.create('Second', 'primitive', {
            'type': 'box', 'dimensions': [2., 3., 4.], 'position': [12., 0., 0.],
        }, self.base.id)
        graph = FeatureGraph([self.base, second])
        original = graph.body_names[second.id]
        candidate = convert_to_direct_model(graph, second.id)
        self.assertEqual(set(candidate.body_names[second.id]), set(original))
        with tempfile.TemporaryDirectory() as output:
            path = Path(output).resolve() / 'direct.fcad'
            save_snapshot(path, candidate.latest_solid, [], [], feature_graph=candidate)
            saved = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(set(saved.body_names[second.id]), set(original))
        solids = list(saved.latest_solid.solids())
        ids = saved.body_names[second.id]
        index = resolve_solid_body_reference(original[0], solids, ids)
        self.assertAlmostEqual(solids[index].volume, graph.results[second.id].solids()[0].volume)

    def test_rejects_conversion_with_blockers_without_changing_original_graph(self):
        old = Feature.create('Blocked tail', 'move', {'translation': [0., 2., 0.]}, self.base.id)
        graph = FeatureGraph([self.base, self.middle, old])
        before = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'Blocked tail'):
            convert_to_direct_model(graph, self.middle.id)
        self.assertEqual(graph.to_data(), before)

    def test_independent_later_sketch_and_extrusion_stay_parametric(self):
        plane = Feature.create('Later plane', 'datum_plane', {'origin': [0., 0., 9.]})
        sketch = Feature.create('Later circle', 'planar_sketch', {'entities': [
            {'type': 'circle', 'center': [0., 0.], 'radius': 1.},
        ]}, plane.id)
        extrusion = Feature.create('Later extrusion', 'extrude', {
            'distance': 'height', 'base_id': self.middle.id, 'operation': 'new_body',
        }, sketch.id)
        graph = FeatureGraph([self.base, self.middle, plane, sketch, extrusion], {'height': '3'})
        candidate = convert_to_direct_model(graph, self.middle.id)
        self.assertEqual(len(candidate.latest_solid.solids()), 2)
        self.assertEqual(candidate.body_names[extrusion.id], graph.body_names[extrusion.id])
        candidate.set_parameters({'height': '5'})
        self.assertGreater(candidate.latest_solid.volume, graph.latest_solid.volume)

    def test_unknown_and_non_solid_steps_cannot_be_frozen(self):
        plane = Feature.create('Plane', 'datum_plane', {'origin': [0., 0., 0.]})
        graph = FeatureGraph([plane, self.base, self.middle])
        with self.assertRaisesRegex(ValueError, 'solid result'):
            analyze_direct_model_cut(graph, plane.id)
        with self.assertRaisesRegex(ValueError, 'no longer exists'):
            analyze_direct_model_cut(graph, 'missing')


if __name__ == '__main__':
    unittest.main()
