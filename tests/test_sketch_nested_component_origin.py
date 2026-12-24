"""Nested sketch anchors use exactly the child frame an assembly step moved."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from zipfile import ZipFile

import numpy as np

from UI.model.ActionManager import ActionManager
from UI.model.component_graph import RIGID_GROUP_KIND, component_occurrence_projection
from UI.model.component_ground import set_parent_ground
from UI.model.feature_graph import Feature, RebuildError, feature_dependencies
from UI.model.joint_origin import live_joint_frame
from UI.model.rigid_joint import prepare_rigid_group
from UI.model.sketch_component_origin import (
    NESTED_ORIGIN_ARCHIVE, NESTED_ORIGIN_WITNESS, make_origin_link, origin_choices,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_as_built_joint import world_basis
from test_component_placement import placed
from test_nested_component_rigid_group import nested_fixture
from test_sketch_linked_instance_origin import point_of, receiver, tilted_projection
from test_sketch_witnessed_component_origin import scoped_sketch


def nested_choice(graph, key):
    label, occurrence, witness, world, mode, parents = origin_choices(graph, None, None, detailed=True)[key]
    return make_origin_link(key, occurrence, witness, pose_model=mode, parent_path=parents), world, label


def ground(graph, key, enabled=True):
    occurrence = component_occurrence_projection(graph)[0][key].occurrence.identity
    return set_parent_ground(graph, occurrence, enabled)


def capture_group(graph, anchor, movers, include_children):
    source, args = prepare_rigid_group(graph, anchor.id, [item.id for item in movers],
                                        include_children=include_children)
    step = Feature.create('Rigid capture', RIGID_GROUP_KIND, args, source)
    candidate = graph.inserting(len(graph.features), [step])
    return candidate, step.id


class NestedOriginProjectionTest(TestCase):
    def test_parent_motion_leaves_ungrounded_leaf_and_projects_finite_stable_zero(self):
        graph, _, _, father, _, child, leaf, _ = nested_fixture()
        graph = ground(graph, leaf)  # One ungrounded link above it is enough.
        moved, position = placed(graph, graph.feature_step(father), (15., -6., 4.))
        link, world, label = nested_choice(moved, leaf)
        self.assertEqual(label, 'Moving A / Payload subassembly / Nested payload')
        self.assertEqual(link['pose_model'], NESTED_ORIGIN_WITNESS)
        self.assertEqual(link['pose_source'], leaf)
        self.assertEqual([row[0] for row in link['parent_path']], [child, father])
        np.testing.assert_allclose(world, (0., 0., 0.), atol=1.e-8)
        configured, _, sketch = receiver(moved, [link])
        self.assertEqual(feature_dependencies(configured.feature_step(sketch.id)) & {father, child, leaf}, {father, child, leaf})
        np.testing.assert_allclose(point_of(configured, sketch.id), tilted_projection(world), atol=1.e-8)
        configured.edit(position.id, parameters={**position.parameters, 'translation': [3., 8., 7.]})
        np.testing.assert_allclose(point_of(configured, sketch.id), tilted_projection(world), atol=1.e-8)
        self.assertNotIn(leaf, origin_choices(moved, leaf, None))
        self.assertNotIn(leaf, origin_choices(moved, None, link['occurrence']))

    def test_two_grounded_links_follow_root_then_unground_stops_later_motion(self):
        graph, _, _, father, _, child, leaf, _ = nested_fixture()
        ready = ground(ground(graph, child), leaf)
        first, original = placed(ready, ready.feature_step(father), (6., 4., -2.))
        free = ground(first, child, False)
        second, later = placed(free, free.feature_step(father), (7., 9., 2.))
        link, world, _ = nested_choice(second, leaf)
        self.assertEqual(link['pose_source'], original.id)
        np.testing.assert_allclose(world, (6., 4., -2.), atol=1.e-8)
        root = origin_choices(second, None, None, detailed=True)[father]
        np.testing.assert_allclose(root[3], (13., 13., 0.), atol=1.e-8)
        self.assertEqual(root[2], later.id)
        configured, _, sketch = receiver(second, [link])
        self.assertIn(sketch.id, [entry.id for entry in configured.deletion_order(original.id)])
        with TemporaryDirectory() as folder:
            file = Path(folder, 'Nested origin.fcad')
            save_snapshot(file, configured.latest_solid, [], [], feature_graph=configured)
            with ZipFile(file) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], NESTED_ORIGIN_ARCHIVE)
            opened = load_snapshot(file, include_feature_graph=True)[-1]
        reopened_link, = opened.feature_step(sketch.id).parameters['links']
        self.assertEqual(reopened_link['parent_path'], link['parent_path'])
        opened.edit(original.id, parameters={**original.parameters, 'translation': [3., 1., 8.]})
        np.testing.assert_allclose(point_of(opened, sketch.id), tilted_projection((3., 1., 8.)), atol=1.e-8)
        suppressed = opened.with_suppression([original.id], True)
        self.assertNotIn(sketch.id, suppressed.results)
        self.assertIn(original.id, suppressed.blocked[sketch.id])
        restored = suppressed.with_suppression([original.id], False)
        np.testing.assert_allclose(point_of(restored, sketch.id), tilted_projection((3., 1., 8.)), atol=1.e-8)

    def test_rigid_group_include_children_is_distinct_from_an_uncaptured_child(self):
        graph, anchor, movers, _, _, _, leaf, payload = nested_fixture()
        baseline = np.asarray(tuple(graph.latest_solid.solids()[2].center()))
        for include in (False, True):
            with self.subTest(include=include):
                captured, step = capture_group(graph, anchor, movers, include)
                link, at_capture, _ = nested_choice(captured, leaf)
                self.assertEqual(link['pose_source'], step if include else leaf)
                np.testing.assert_allclose(at_capture, (0., 0., 0.), atol=1.e-8)
                configured, _, sketch = receiver(captured, [link])
                configured.set_parameters({'fixed_x': '8', 'spin': '-21'})
                start, end = (live_joint_frame(state, anchor.id) for state in (captured, configured))
                rotation = world_basis(end) @ world_basis(start).T
                move = np.asarray(tuple(end.origin)) - rotation @ np.asarray(tuple(start.origin))
                bodies = configured.latest_solid.solids()
                self.assertEqual(configured.body_names[configured.latest_solid_id][2], payload)
                expected_body = rotation @ baseline + move if include else baseline
                np.testing.assert_allclose(tuple(bodies[2].center()), expected_body, atol=1.e-8)
                self.assertGreater(np.linalg.norm(move), 1.)
                np.testing.assert_allclose(point_of(configured, sketch.id),
                                           tilted_projection(move if include else (0., 0., 0.)), atol=1.e-8)

    def test_stale_chain_wrong_owner_and_downgraded_archives_are_refused(self):
        graph, _, _, _, _, _, leaf, _ = nested_fixture()
        link, _, _ = nested_choice(graph, leaf)
        stale = {'parent_path': [*link['parent_path'][:-1], [link['parent_path'][-1][0], 'f' * 32]]}
        with self.assertRaisesRegex(RebuildError, 'different parent chain'):
            receiver(graph, [{**link, **stale}])
        with self.assertRaisesRegex(RebuildError, 'removed, shared, or replaced'):
            scoped_sketch(graph, link, link['occurrence'])
        with self.assertRaisesRegex(ValueError, 'Invalid parent chain'):
            make_origin_link(leaf, link['occurrence'], leaf, pose_model=NESTED_ORIGIN_WITNESS,
                             parent_path=(link['parent_path'][0], link['parent_path'][0]))
        configured, _, sketch = receiver(graph, [link])
        with TemporaryDirectory() as folder:
            file = Path(folder, 'Nested.fcad')
            downgrade = Path(folder, 'Old version.fcad')
            save_snapshot(file, configured.latest_solid, [], [], feature_graph=configured)
            with ZipFile(file) as archive, ZipFile(downgrade, 'w') as old:
                for name in archive.namelist():
                    data = archive.read(name)
                    if name == 'manifest.json':
                        data = json.dumps({**json.loads(data), 'version': 561})
                    old.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'nested occurrence origin projection archive version'):
                load_snapshot(downgrade, include_feature_graph=True)
        self.assertIn(sketch.id, configured.results)

    def test_sketch_command_preserves_the_selected_chain_and_undo_restores_input(self):
        graph, _, _, _, _, _, leaf, _ = nested_fixture()
        expected, _, _ = nested_choice(graph, leaf)
        configured, _, sketch = receiver(graph)
        manager = ActionManager(None)
        manager.sketch_editing = True
        manager.history_edit_graph, manager.history_edit_id = configured, sketch.id
        manager.activated_sketch_id = 1
        manager.sketchs_data[1] = {'sketch_func': []}
        manager.render_history_sketch = Mock()
        manager.flush_history_tools = Mock()
        self.assertTrue(manager.project_sketch_component_origin(leaf, expected['occurrence'], leaf))
        picked, = manager.history_edit_graph.feature_step(sketch.id).parameters['links']
        self.assertEqual(picked['parent_path'], expected['parent_path'])
        self.assertEqual(picked['pose_model'], expected['pose_model'])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), configured.to_data())
