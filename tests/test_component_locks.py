"""Evaluate assembly state steps in their actual Timeline position."""
from pathlib import Path
import tempfile
import unittest

from UI.model.component_graph import component_occurrence_projection, new_component_parameters, prepare_child_component
from UI.model.component_ground import active_grounds, set_parent_ground
from UI.model.component_pin import active_pins, set_component_pin
from UI.model.component_placement import PLACEMENT_KIND, prepare_placement
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version


def append(graph, kind, args, source=None):
    step = Feature.create(kind, kind, args, source)
    return graph.inserting(len(graph.features), [step]), step


def assembly():
    graph = FeatureGraph()
    for x in (0., 20.):
        graph, _ = append(graph, 'primitive', {'type': 'box', 'dimensions': [3, 4, 5],
                                                'position': [x, 0., 0.]}, graph.latest_solid_id)
    solid = graph.latest_solid_id
    graph, parent = append(graph, 'component_create', new_component_parameters('Parent'))
    original, moving = graph.body_names[solid]
    graph, _ = append(graph, 'component_assign', {'body_ids': [original], 'destination': parent.id}, solid)
    occurrence = component_occurrence_projection(graph)[0][parent.id].occurrence.identity
    return graph, parent.id, occurrence, moving


class ComponentLockTest(unittest.TestCase):
    def test_pose_pin_is_metadata_and_blocks_move_until_unpin(self):
        base, parent, occurrence, _ = assembly()
        pinned = set_component_pin(base, occurrence, True)
        self.assertTrue(pinned.latest_solid.is_same(base.latest_solid))
        self.assertIn(occurrence, active_pins(pinned.features, pinned.results))
        with self.assertRaisesRegex(ValueError, 'Unpin'):
            prepare_placement(pinned, parent, (5., 0., 0.))
        locked_body = pinned.body_names[pinned.latest_solid_id][0]
        with self.assertRaisesRegex(ValueError, 'Unpin'):
            append(pinned, 'move', {'body_targets': [locked_body], 'translation': [4., 0., 0.]},
                   pinned.latest_solid_id)
        unlocked = set_component_pin(pinned, occurrence, False)
        self.assertNotIn(occurrence, active_pins(unlocked.features, unlocked.results))
        prepare_placement(unlocked, parent, (5., 0., 0.))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'pin.fcad'
            save_snapshot(path, pinned.latest_solid, [], [], feature_graph=pinned)
            self.assertEqual(archive_version(path), 149)
            *_, reopened = load_snapshot(path, include_feature_graph=True)
            self.assertIn(occurrence, active_pins(reopened.features, reopened.results))

    def test_ground_child_follows_parent_but_rejects_independent_move(self):
        base, parent, occurrence, body = assembly()
        child_graph, child = prepare_child_component(base, occurrence, 'Child')
        child_graph, _ = append(child_graph, 'component_assign', {'body_ids': [body], 'destination': child},
                                child_graph.latest_solid_id)
        identity = component_occurrence_projection(child_graph)[0][child].occurrence.identity
        fixed = set_parent_ground(child_graph, identity, True)
        self.assertIn(child, active_grounds(fixed.features, fixed.results))
        with self.assertRaisesRegex(ValueError, 'Unground'):
            prepare_placement(fixed, child, (4., 0., 0.))
        source, plan = prepare_placement(fixed, parent, (4., 0., 0.))
        moved, _ = append(fixed, PLACEMENT_KIND, plan, source)
        for before, after in zip(fixed.latest_solid.solids(), moved.latest_solid.solids(), strict=True):
            self.assertAlmostEqual(after.center().X - before.center().X, 4.)
