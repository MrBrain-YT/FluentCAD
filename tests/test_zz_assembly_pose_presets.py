"""Portable, named assembly states with no silent rebinding of joint references."""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

from UI.model.assembly_pose_preset import (
    POSE_PRESET_KIND, apply_assembly_pose, pose_dependencies, read_preset, review_assembly_pose,
    save_assembly_pose,
)
from UI.model.feature_graph import Feature
from UI.model.rigid_joint import drive_revolute_joint, drive_slider_joint
from UI.model.snapshot import load_snapshot, save_snapshot
from test_zz_assembly_motion import poses, rewrite_version
from test_zz_serial_joints import native_chain


class AssemblyPosePresetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.graph, cls.steps, cls.link, _ = native_chain(add_link=True)

    def test_save_does_not_move_any_body_then_recall_both_exact_joint_and_linked_state(self):
        initial, identity = save_assembly_pose(self.graph, '  Home  ')
        info = initial.results[identity]
        self.assertEqual(initial.feature_step(identity).name, 'Home')
        self.assertIs(initial.latest_solid, self.graph.latest_solid)
        self.assertEqual(pose_dependencies(info.parameters()), {step.id for step in (*self.steps, self.link)})
        moved = drive_revolute_joint(initial, self.steps[-1].id, 37.)
        moved = drive_slider_joint(moved, self.steps[1].id, 6.)
        ready, deployed = save_assembly_pose(moved, 'Deployed')
        restored = apply_assembly_pose(ready, identity)
        self.assertEqual(poses(restored, self.steps), (24., 2.5, -27.))
        for a, b in zip(restored.latest_solid.solids(), initial.latest_solid.solids(), strict=True):
            np.testing.assert_allclose(tuple(a.center()), tuple(b.center()), atol=1e-8)
            self.assertTrue(a.wrapped.IsPartner(b.wrapped))
        self.assertEqual({identity, deployed}, {step.id for step in restored.steps_of_kind(POSE_PRESET_KIND)})
        applied = apply_assembly_pose(restored, deployed)
        self.assertEqual(poses(applied, self.steps), poses(ready, self.steps))
        self.assertIs(apply_assembly_pose(applied, deployed), applied)

    def test_duplicate_limit_and_stale_suppression_leave_names_and_breps_untouched(self):
        graph, identity = save_assembly_pose(self.graph, 'Hinge reset')
        before = graph.to_data()
        for name in ('hinge RESET', ' ', 'bad\ncaption', 'a'*81):
            with self.subTest(name=name), self.assertRaises(ValueError):
                save_assembly_pose(graph, name)
        stock = graph.inserting(len(graph.features), [Feature.create(
            f'Pose {n}', POSE_PRESET_KIND, graph.feature_step(identity).parameters) for n in range(23)])
        with self.assertRaisesRegex(ValueError, 'at most 24'):
            save_assembly_pose(stock, 'Overflow')
        silent = graph.with_suppression([self.link.id], True)
        self.assertIn(identity, silent.results)
        self.assertIn(self.link.id, graph.results)
        with self.assertRaisesRegex(ValueError, 'no longer matches'):
            review_assembly_pose(silent, identity)
        self.assertEqual(graph.to_data(), before)
        self.assertEqual(graph.deletion_order(self.steps[0].id)[-1].id, identity)

    def test_changed_limits_refuse_an_old_pose_without_clamping_or_overwriting(self):
        graph, identity = save_assembly_pose(self.graph, 'Saved')
        wrist = self.steps[-1]
        constrained = drive_revolute_joint(graph, wrist.id, 38., limits={'minimum': 20., 'maximum': 79.})
        current = constrained.latest_solid
        with self.assertRaisesRegex(ValueError, 'outside its joint limits'):
            apply_assembly_pose(constrained, identity)
        self.assertIs(constrained.latest_solid, current)
        self.assertEqual(poses(constrained, self.steps)[-1], 38.)

    def test_a_forged_pose_cannot_move_a_joint_or_break_a_saved_ratio(self):
        graph, identity = save_assembly_pose(self.graph, 'Audit')
        valid = graph.feature_step(identity).parameters
        invalid = deepcopy(valid)
        invalid['joints'][1]['value'] = 7.
        with self.assertRaisesRegex(ValueError, 'invalid joint or Motion Link'):
            read_preset(invalid)
        invalid = deepcopy(valid)
        invalid['joints'][2]['kind'] = {'bad': 1}
        with self.assertRaisesRegex(ValueError, 'invalid joint or Motion Link'):
            read_preset(invalid)
        # A subtly different stationary frame ID can parse but never rebind.
        invalid = deepcopy(valid)
        invalid['joints'][2]['stationary'] = 'another-origin'
        tampered = graph.replacing(replace(graph.feature_step(identity), parameters=invalid))
        self.assertIs(tampered.latest_solid, graph.latest_solid)
        with self.assertRaisesRegex(ValueError, 'no longer matches'):
            apply_assembly_pose(tampered, identity)

    def test_version_gate_covers_presets_in_saved_undo_and_redo(self):
        ready, identity = save_assembly_pose(self.graph, 'Portable')
        cases = ((ready, {}), (self.graph, {'undo':[ready.to_data()], 'redo':[]}),
                 (self.graph, {'undo':[], 'redo':[ready.to_data()]}))
        with TemporaryDirectory() as folder:
            for index, (graph, history) in enumerate(cases):
                with self.subTest(index=index):
                    path = Path(folder, f'assembly-{index}.fcad')
                    save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph,
                                  graph_history=history or None)
                    loaded = load_snapshot(path, include_feature_graph=True)[-1]
                    self.assertEqual(loaded.to_data(), graph.to_data())
                    if graph is ready:
                        self.assertEqual(loaded.results[identity], ready.results[identity])
                    self.assertEqual(rewrite_version(path, 239), 240)
                    with self.assertRaisesRegex(ValueError, 'position preset archive version'):
                        load_snapshot(path)
