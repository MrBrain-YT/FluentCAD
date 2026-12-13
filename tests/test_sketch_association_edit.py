"""Model edits refuse a surviving, but silently retargeted, consumer."""
from types import SimpleNamespace
import unittest

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_association_edit import dependent_profile_selections, require_sketch_association_edit
from UI.model.sketch_pattern import edit_rectangular_pattern
from UI.model.sketch_projection_curves import sketch_curve_name


class SketchAssociationEditTest(unittest.TestCase):
    def test_existing_unkeyed_extrude_does_not_jump_to_a_new_pattern_region(self):
        plane = Feature.create('Origin', 'datum_plane', {})
        circle = {'type': 'circle', 'center': 'o', 'radius': 1.}
        axis = {'type': 'line', 'points': ['a', 'b'], 'construction': True}
        sketch = Feature.create('Pattern', 'planar_sketch', {
            'points': {'o': [0., 0.], 'a': [0., -3.], 'b': [2., -3.]},
            'entities': [circle, axis],
            'patterns': [{'id': 'row', 'kind': 'rectangular', 'curves': [sketch_curve_name(circle, 0)],
                          'direction': sketch_curve_name(axis, 0), 'count_x': 2, 'count_y': 1,
                          'spacing_x': 4., 'spacing_y': 0.}],
        }, plane.id)
        extrusion = Feature.create('Legacy profile zero', 'extrude', {'distance': 2.}, sketch.id)
        graph = FeatureGraph([plane, sketch, extrusion])
        before = graph.to_data()
        params = graph.features[1].parameters
        params['patterns'][0]['spacing_x'] = 1.5
        raw = FeatureGraph.from_data(before, previous=graph)
        raw.edit(sketch.id, parameters=params)
        self.assertIn(extrusion.id, raw.results)  # a successful rebuild is not sufficient
        self.assertNotEqual(graph.results[sketch.id].profile_keys[0], raw.results[sketch.id].profile_keys[0])
        with self.assertRaisesRegex(ValueError, 'required by downstream feature'):
            edit_rectangular_pattern(graph, sketch.id, 'row', (2, 1, 1.5, 0., False, False, 'spacing', 'spacing'), ())
        self.assertEqual(graph.to_data(), before)

    def test_implicit_loft_and_emboss_selectors_are_checked_only_for_the_edited_sketch(self):
        sketch_id = 'editable-sketch'
        loft = Feature.create('Loft', 'loft', {
            'sections': [{'sketch_id': 'other-sketch', 'profile_key': 'irrelevant'},
                         {'sketch_id': sketch_id}],
        })
        emboss = Feature.create('Emboss', 'emboss', {
            'profiles': [{'sketch_id': sketch_id, 'profile_key': 'known'},
                         {'sketch_id': 'other-sketch'}],
        }, 'independent-solid')
        ignore = Feature.create('Thin extrusion', 'extrude', {'curves': [[sketch_id, 'edge']]}, sketch_id)

        def state(keys, features):
            return SimpleNamespace(results={sketch_id: SimpleNamespace(profile_keys=keys)},
                                   features=features, link_issues={}, blocked={})

        base = state(('default', 'known'), (loft, emboss, ignore))
        self.assertEqual([(feature.name, selector) for feature, selector in dependent_profile_selections(base, sketch_id)],
                         [('Loft', {'sketch_id': sketch_id}), ('Emboss', {'sketch_id': sketch_id, 'profile_key': 'known'})])
        swapped = state(('known', 'default'), base.features)
        with self.assertRaisesRegex(ValueError, 'Loft'):
            require_sketch_association_edit(base, swapped, sketch_id, 'Pattern edit')
        no_known_key = state(('default', 'retargeted'), base.features)
        with self.assertRaisesRegex(ValueError, 'Emboss'):
            require_sketch_association_edit(base, no_known_key, sketch_id, 'Mirror edit')
        only_keyed = state(('default', 'known'), (emboss, ignore))
        require_sketch_association_edit(only_keyed, swapped, sketch_id, 'Move')


class PatternSnapshotCoverageTest(unittest.TestCase):
    def test_each_pattern_opt_in_gates_live_history_and_recovery_only(self):
        from UI.model.sketch_pattern import SKETCH_X_DIRECTION, has_v41_sketch_pattern_manifest

        def graph(entry):
            return {'features': [{'kind': 'planar_sketch', 'parameters': {'patterns': [entry]}}]}

        archives = (
            lambda item: {'feature_graph': item},
            lambda item: {'graph_history': {'undo': [item]}},
            lambda item: {'graph_history': {'redo': [item]}},
            lambda item: {'sketch_draft': {'graph': item}},
        )
        entries = (
            {'kind': 'circular', 'suppressed_instances': ['1']},
            {'kind': 'circular', 'symmetric': True},
            {'kind': 'rectangular', 'direction_y': 'a-second-named-curve'},
            {'kind': 'rectangular', 'direction': SKETCH_X_DIRECTION},
        )
        legacy = (
            {'kind': 'rectangular', 'suppressed_instances': ['1:0'], 'direction': 'ordinary-axis'},
            {'kind': 'circular', 'angle': 180., 'suppressed_instances': []},
        )
        for archive in archives:
            for entry in entries:
                self.assertTrue(has_v41_sketch_pattern_manifest(archive(graph(entry))))
            for entry in legacy:
                self.assertFalse(has_v41_sketch_pattern_manifest(archive(graph(entry))))
