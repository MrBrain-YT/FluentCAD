"""Grounding a child carries its exact native geometry without a snap."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from UI.model.component_graph import component_occurrence_projection
from UI.model.component_ground import GROUND_KIND, set_parent_ground
from UI.model.component_placement import PLACEMENT_KIND, prepare_placement
from UI.model.feature_graph import Feature, RebuildError, feature_dependencies
from UI.model.rigid_joint import FOLLOW_GROUNDED, prepare_rigid_group
from UI.model.snapshot import load_snapshot, save_snapshot
from test_nested_component_rigid_group import nested_fixture


class GroundToParentTest(unittest.TestCase):
    def test_only_fully_grounded_chains_follow_and_unground_keeps_world_pose(self):
        graph, anchor, movers, father, _, child, leaf, payload = nested_fixture()
        records, _, _ = component_occurrence_projection(graph)
        child_occ, leaf_occ = (records[key].occurrence.identity for key in (child, leaf))
        leaf_only = set_parent_ground(graph, leaf_occ, True)
        self.assertIs(leaf_only.latest_solid, graph.latest_solid)
        self.assertNotIn(payload, prepare_placement(leaf_only, father, (8, 0, 0))[1]['members'])
        bound = set_parent_ground(leaf_only, child_occ, True)
        step = bound.features[-1]
        self.assertEqual(step.kind, GROUND_KIND)
        self.assertEqual(feature_dependencies(step), {father, child})
        source, args = prepare_placement(bound, father, (8, 0, 0), use_contact=False)
        self.assertIn(payload, args['members'])
        move = Feature.create('Capture Position', PLACEMENT_KIND, args, source)
        shifted = bound.inserting(len(bound.features), (move,))
        self.assertIn(move.id, shifted.results)
        self.assertAlmostEqual(shifted.latest_solid.solids()[2].center().X,
                               graph.latest_solid.solids()[2].center().X + 8.)
        self.assertTrue(shifted.latest_solid.solids()[5].is_same(graph.latest_solid.solids()[5]))
        released = set_parent_ground(shifted, child_occ, False)
        self.assertIs(released.latest_solid, shifted.latest_solid)
        self.assertNotIn(payload, prepare_placement(released, father, (1, 0, 0))[1]['members'])
        _, group = prepare_rigid_group(bound, anchor.id, [step.id for step in movers])
        self.assertTrue(group[FOLLOW_GROUNDED])
        self.assertEqual(set(group['movers'][0]['children']), {child, leaf})
        self.assertIn(payload, group['movers'][0]['members'])

    def test_raw_move_cannot_break_relative_lock_and_roundtrip_has_version(self):
        graph, _, _, _, _, _, leaf, payload = nested_fixture()
        leaf_occ = graph.results[leaf].occurrence.identity
        bound = set_parent_ground(graph, leaf_occ, True)
        move = Feature.create('Move one grounded body', 'move',
                              {'body_targets': [payload], 'translation': [1, 0, 0]}, bound.latest_solid_id)
        with self.assertRaisesRegex(RebuildError, 'grounded'):
            bound.inserting(len(bound.features), (move,))
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'grounded.fcad'
            save_snapshot(path, bound.latest_solid, [], [], feature_graph=bound)
            with ZipFile(path) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 128)
            self.assertIsNotNone(load_snapshot(path, include_feature_graph=True))
