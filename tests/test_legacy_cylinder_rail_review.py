"""Reviewed legacy migration cannot retarget even an already swapped pipe."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from UI.model.feature_graph import Feature
from UI.model.legacy_cylinder_rail_review import legacy_cylinder_rail_candidates, review_legacy_cylinder_rails
from UI.model.project_to_surface import FACE_PAIR_GROUP
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tracked_generic_cylinder_rails import TRACKED_GENERIC_CYLINDER_RAILS
from test_tracked_generic_cylinder_rails import attach_pipe, design, rail_position, section, source_parameters


def legacy_design():
    graph, first, second, receiver = design(-30.)
    recipe, geometry = section(graph, first, second, link_id='historical-intersection')
    graph.edit(receiver.id, parameters={'entities': [], 'links': [recipe]})
    graph, pipe = attach_pipe(graph, receiver, geometry.edges[0][0])
    return graph, first, second, receiver, pipe, recipe


class ReviewedLegacyRailUpgradeTest(TestCase):
    def assert_center(self, result, witness):
        self.assertLess((result.center() - witness).length, 2.e-6)

    def test_original_archive_unchanged_review_preserves_direct_pipe_and_saves_explicit_upgrade(self):
        graph, _, _, receiver, pipe, old = legacy_design()
        self.assertEqual(graph.feature_step(receiver.id).parameters['links'][0]['direction_mode'], FACE_PAIR_GROUP)
        with TemporaryDirectory() as work:
            original = Path(work) / 'Legacy work.fcad'
            updated = Path(work) / 'Locked branches.fcad'
            save_snapshot(original, graph.latest_solid, [], [], feature_graph=graph)
            baseline_bytes = original.read_bytes()
            opened = load_snapshot(original, include_feature_graph=True)[-1]
            baseline = opened.to_data()
            self.assertEqual(legacy_cylinder_rail_candidates(opened, receiver.id), (old['id'],))
            review = review_legacy_cylinder_rails(opened, receiver.id, old['id'])
            self.assertEqual(review.pipe_names, (pipe.name,))
            self.assertEqual(len(review.branches), 2)
            self.assertTrue(review.branches[0].role.startswith('negative:'))
            self.assertEqual(opened.to_data(), baseline)
            applied = review.apply(opened)
            self.assertIsNot(applied, review.candidate)
            new_recipe, = applied.feature_step(receiver.id).parameters['links']
            self.assertEqual(new_recipe['id'], old['id'])
            self.assertEqual(new_recipe['target_face'], old['target_face'])
            self.assertEqual(new_recipe['source_face'], old['source_face'])
            self.assertEqual(new_recipe['direction_mode'], TRACKED_GENERIC_CYLINDER_RAILS)
            self.assertEqual(applied.feature_step(pipe.id), opened.feature_step(pipe.id))
            self.assertEqual(applied.body_names[pipe.id], opened.body_names[pipe.id])
            self.assert_center(applied.results[pipe.id], rail_position(-30., -1))
            self.assertEqual(legacy_cylinder_rail_candidates(applied, receiver.id), ())
            save_snapshot(updated, applied.latest_solid, [], [], feature_graph=applied)
            reopened = load_snapshot(updated, include_feature_graph=True)[-1]
            for angle in (0., 30.):
                reopened.set_parameters(source_parameters(angle))
                self.assert_center(reopened.results[pipe.id], rail_position(angle, -1))
            self.assertEqual(original.read_bytes(), baseline_bytes)
            self.assertEqual(opened.to_data(), baseline)

    def test_historically_swapped_pipe_is_not_moved_back_during_upgrade(self):
        graph, _, _, receiver, pipe, old = legacy_design()
        graph.set_parameters(source_parameters(30.))
        self.assert_center(graph.results[pipe.id], rail_position(30., 1))
        review = review_legacy_cylinder_rails(graph, receiver.id, old['id'])
        self.assertTrue(review.branches[0].role.startswith('positive:'))
        applied = review.apply(graph)
        self.assert_center(applied.results[pipe.id], rail_position(30., 1))
        applied.set_parameters(source_parameters(-30.))
        self.assert_center(applied.results[pipe.id], rail_position(-30., 1))
        self.assert_center(graph.results[pipe.id], rail_position(30., 1))

    def test_stale_review_and_unresolved_intersection_never_modify_graph(self):
        graph, _, _, receiver, pipe, old = legacy_design()
        review = review_legacy_cylinder_rails(graph, receiver.id, old['id'])
        graph.set_parameters(source_parameters(0.))
        changed = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'changed'):
            review.apply(graph)
        self.assertEqual(graph.to_data(), changed)
        graph.set_parameters(source_parameters(30., 12.))
        unresolved = graph.to_data()
        self.assertEqual(legacy_cylinder_rail_candidates(graph, receiver.id), ())
        self.assertIn(pipe.id, graph.blocked)
        with self.assertRaisesRegex(ValueError, 'resolved legacy'):
            review_legacy_cylinder_rails(graph, receiver.id, old['id'])
        self.assertEqual(graph.to_data(), unresolved)

    def test_declines_a_pipe_with_later_body_dependents(self):
        graph, _, _, receiver, pipe, old = legacy_design()
        move = Feature.create('Later pipe position', 'move', {
            'translation': [4., 0., 0.], 'body_targets': [graph.body_names[pipe.id][0]],
        }, pipe.id)
        graph = graph.inserting(len(graph.features), [move])
        self.assertIn(move.id, graph.results)
        baseline = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'directly linked straight pipes'):
            review_legacy_cylinder_rails(graph, receiver.id, old['id'])
        self.assertEqual(graph.to_data(), baseline)
