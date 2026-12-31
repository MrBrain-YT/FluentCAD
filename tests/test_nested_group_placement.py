"""Native position sets for the exact body scope of a nested Rigid Group."""

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import build123d as cad

from test_nested_component_rigid_group import nested_fixture, roots
from UI.model import component_placement
from UI.model.component_graph import (
    MAX_COMPONENT_NESTING, RIGID_GROUP_KIND, new_component_parameters, prepare_child_component,
)
from UI.model.component_ground import set_parent_ground
from UI.model.component_pin import set_component_pin
from UI.model.component_placement import (
    POSITION_SET_KIND, prepare_group_position_set, prepare_position_set,
)
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError, feature_dependencies
from UI.model.rigid_joint import prepare_rigid_group
from UI.model.snapshot import load_snapshot, save_snapshot


_OFFSET = (4.25, -7.5, 12.)


def group_scope(graph, anchor, movers, *, include=True):
    source, args = prepare_rigid_group(graph, anchor.id, [step.id for step in movers], include_children=include)
    endpoints = (args['anchor'], *args['movers'])
    occurrences = tuple(row['occurrence'] for row in endpoints)
    names = {name for row in endpoints for name in row['members']}
    return occurrences, names, Feature.create('Rigid Group', RIGID_GROUP_KIND, args, source)


def capture(plan):
    args = plan.arguments((_OFFSET,) * len(plan.members))
    return Feature.create('Capture Positions', POSITION_SET_KIND, args, plan.source)


class NestedGroupPlacementTest(TestCase):
    def assert_moved(self, graph, moved, indices):
        self.assertEqual(graph.body_names[graph.latest_solid_id], moved.body_names[moved.latest_solid_id])
        for i, (before, after) in enumerate(zip(graph.latest_solid.solids(), moved.latest_solid.solids(), strict=True)):
            expected = cad.Vector(*_OFFSET) if i in indices else cad.Vector()
            self.assertLess((after.center() - before.center() - expected).length, 1.e-7)

    def test_anchor_and_follower_subtrees_move_together_and_replay_after_a_pose_change(self):
        base, station, (arm, plate), _, _, _, leaf, _ = nested_fixture()
        base, child = prepare_child_component(base, roots(base)['Moving B'][1], 'Plate insert')
        transfer = Feature.create('Assign insert', 'component_assign', {
            'destination': child, 'body_ids': [base.body_names[base.latest_solid_id][4]],
        }, base.latest_solid_id)
        base = base.inserting(len(base.features), (transfer,))
        occurrences, names, joint = group_scope(base, arm, (station, plate))
        plan = prepare_group_position_set(base, occurrences, names)
        self.assertEqual(tuple(member.occurrence for member in plan.members[:3]), occurrences)
        self.assertEqual([member.creation_id for member in plan.members[3:]], [leaf, child])
        self.assertEqual([member.indices for member in plan.members], [(1,), (0,), (3,), (2,), (4,)])
        position = capture(plan)
        self.assertEqual(set(position.parameters), {'placements'})
        graph = base.inserting(len(base.features), (joint,))
        moved = base.inserting(len(base.features), (position, replace(joint, input_id=position.id)))
        self.assertFalse(moved.blocked)
        self.assertTrue(graph.latest_solid.solids()[5].is_same(moved.latest_solid.solids()[5]))
        for state in (graph, moved):
            state.set_parameters({'fixed_x': '12', 'spin': '-58'})
        self.assert_moved(graph, moved, range(5))
        restored = FeatureGraph.from_data(moved.to_data())
        self.assertFalse(restored.blocked)
        self.assert_moved(graph, restored, range(5))
        again = prepare_group_position_set(restored.before(joint.id), occurrences, names)
        self.assertTrue(all(member.prior == position.id and member.origin == _OFFSET for member in again.members))
        next_step = capture(again)
        prefix = restored.before(joint.id)
        repeated = prefix.inserting(len(prefix.features), (next_step, replace(joint, input_id=next_step.id)))
        self.assertFalse(repeated.blocked)
        self.assert_moved(restored, repeated, range(5))

    def test_only_required_children_and_unbroken_ground_chains_follow(self):
        graph, anchor, movers, _, _, child, leaf, payload = nested_fixture()
        occurrences, names, _ = group_scope(graph, anchor, movers, include=False)
        self.assertNotIn(payload, names)
        for ground, include, carrier, indices in (
                (None, False, None, (0, 1, 3, 4)),
                (leaf, True, child, range(5)),
                (child, False, None, range(5))):
            with self.subTest(ground=ground):
                if ground:
                    graph = set_parent_ground(graph, graph.results[ground].occurrence.identity, True)
                required = names | {payload} if include else names
                plan = prepare_group_position_set(graph, occurrences, required)
                self.assertEqual([member.creation_id for member in plan.members[3:]], [carrier] if carrier else [])
                position = capture(plan)
                moved = graph.inserting(len(graph.features), (position,))
                self.assertFalse(moved.blocked)
                self.assert_moved(graph, moved, indices)

    def test_no_partial_ownership_unrelated_body_pinned_root_or_independent_child_edit(self):
        base, anchor, movers, _, _, _, leaf, payload = nested_fixture()
        occurrences, names, _ = group_scope(base, anchor, movers)
        current = base.body_names[base.latest_solid_id]
        for invalid in (names | {current[5]}, names - {current[4]}, names | {'missing'}):
            with self.assertRaises(ValueError):
                prepare_group_position_set(base, occurrences, invalid)
        with self.assertRaises(ValueError):
            prepare_group_position_set(base, occurrences[::2], names - {current[1]})
        with self.assertRaises(ValueError):
            prepare_position_set(base, (*occurrences, base.results[leaf].occurrence.identity))
        sibling_graph, sibling = prepare_child_component(base, occurrences[1], 'Unselected sibling')
        transfer = Feature.create('Attach spare', 'component_assign', {
            'body_ids': [current[5]], 'destination': sibling,
        }, sibling_graph.latest_solid_id)
        sibling_graph = sibling_graph.inserting(len(sibling_graph.features), (transfer,))
        subset = prepare_group_position_set(sibling_graph, occurrences, names)
        self.assertNotIn(sibling, {member.creation_id for member in subset.members})
        pinned = set_component_pin(base, occurrences[0], True)
        with self.assertRaisesRegex(ValueError, 'Unpin'):
            prepare_group_position_set(pinned, occurrences, names)
        plan = prepare_group_position_set(base, occurrences, names)
        position = capture(plan)
        self.assertIn(position.id, pinned.inserting(len(pinned.features), (position,)).blocked)
        # A reassignment to the same owner still invalidates the saved witness.
        assign = Feature.create('Reassign', 'component_assign', {'body_ids': [payload], 'destination': leaf},
                                base.latest_solid_id)
        stale = base.inserting(len(base.features), (assign, position))
        self.assertIn(position.id, stale.blocked)
        self.assertIs(stale.latest_solid, base.latest_solid)

    def test_replay_rejects_an_orphan_or_a_different_displacement(self):
        graph, anchor, movers, *_ = nested_fixture()
        occurrences, names, _ = group_scope(graph, anchor, movers)
        plan = prepare_group_position_set(graph, occurrences, names)
        position = capture(plan)
        rows = position.parameters['placements']
        orphan = replace(position, parameters={'placements': [rows[0], *rows[2:]]})
        self.assertIn(position.id, graph.inserting(len(graph.features), (orphan,)).blocked)
        with self.assertRaisesRegex(ValueError, 'same translation'):
            plan.arguments((_OFFSET,) * 3 + ((2., 0., 0.),))
        split = replace(position, parameters={'placements': [*rows[:3], {**rows[3], 'translation': [2., 0., 0.]}]})
        with self.assertRaisesRegex(RebuildError, 'same translation'):
            graph.inserting(len(graph.features), (split,))

    def test_deep_group_exceeds_twelve_rows_without_losing_dependencies_or_rescanning_solids(self):
        graph, anchor, movers, father, _, _, leaf, _ = nested_fixture()
        source, parent = graph.latest_solid_id, leaf
        additions = []
        for i in range(9):
            if i >= MAX_COMPONENT_NESTING - 2:
                parent = father
            child = Feature.create('Insert', 'component_create', new_component_parameters(f'Insert {i}', parent=parent))
            box = Feature.create('Box', 'primitive', {
                'type': 'box', 'dimensions': [1, 2, 3], 'position': [60 + 10 * i, 0, 0],
            }, source)
            assign = Feature.create('Attach insert', 'component_assign', {
                'body_ids': [f'body:{box.id}'], 'destination': child.id,
            }, box.id)
            additions.extend((child, box, assign))
            parent, source = child.id, box.id
        graph = graph.inserting(len(graph.features), additions)
        occurrences, names, joint = group_scope(graph, anchor, movers)
        with patch.object(component_placement, '_solid', wraps=component_placement._solid) as solid:
            plan = prepare_group_position_set(graph, occurrences, names)
        self.assertLessEqual(solid.call_count, len(graph.features))
        self.assertEqual(len(plan.members), 13)
        position = capture(plan)
        self.assertTrue({child.id, assign.id} <= feature_dependencies(position))
        with self.assertRaises(ValueError):
            prepare_position_set(graph, tuple(member.occurrence for member in plan.members))
        moved = graph.inserting(len(graph.features), (position, replace(joint, input_id=position.id)))
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'nested.fcad'
            save_snapshot(path, moved.latest_solid, [], [], feature_graph=moved)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(restored.to_data(), moved.to_data())
        self.assertFalse(restored.blocked)
        self.assert_moved(graph, restored, set(range(15)) - {5})
