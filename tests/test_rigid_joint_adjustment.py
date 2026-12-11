"""Per-joint stationary-frame gaps, signed twist and reversible exact editing."""

import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from test_rigid_joint_independent import add_joint, assert_joined, fixture
from test_rigid_joint_full import fixture as full_fixture

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.rigid_joint_dialog import RigidJointDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import live_joint_frame
from UI.model.rigid_joint import (JOINT_TARGET_KEYS, RIGID_JOINT_KIND, edit_rigid_joint_target, prepare_rigid_joint)
from UI.model.snapshot import load_snapshot, save_snapshot


def normalized_fixture():
    raw, a, b = fixture()
    one, first = add_joint(raw, a, 'aligned')
    graph, second = add_joint(one, b, 'full')
    return graph, a, b, first, second


def compatibility_fixtures(directory):
    original, a, b, first, second = normalized_fixture()
    changed = edit_rigid_joint_target(original, second.id, (2, -3, 5), 60)
    for state in ('live', 'undo', 'redo'):
        current = changed if state == 'live' else original
        src = directory / f'{state}-v15.fcad'
        save_snapshot(src, current.latest_solid, [], [], feature_graph=current,
                      graph_history={key: [changed.to_data()] if key == state else [] for key in ('undo', 'redo')})
        with ZipFile(src) as archive, ZipFile(directory / f'{state}-forced-v14.fcad', 'w') as downgrade:
            for name in archive.namelist():
                content = archive.read(name)
                if name == 'manifest.json':
                    content = json.dumps({**json.loads(content), 'version': 14})
                downgrade.writestr(name, content)
    return a, b, first, second


def assert_adjusted(case, graph, pair, offset, degrees):
    moving, fixed = (live_joint_frame(graph, entry.id) for entry in pair)
    case.assertIsNotNone(moving)
    case.assertIsNotNone(fixed)
    stationary = np.asarray([tuple(fixed.x_dir), tuple(fixed.y_dir), tuple(fixed.z_dir)])
    np.testing.assert_allclose(tuple(moving.origin), np.asarray(tuple(fixed.origin)) + np.asarray(offset) @ stationary,
                               atol=1.e-8)
    turn = math.radians(degrees)
    np.testing.assert_allclose(tuple(moving.x_dir), math.cos(turn) * stationary[0] + math.sin(turn) * stationary[1],
                               atol=1.e-8)
    np.testing.assert_allclose(tuple(moving.y_dir), -math.sin(turn) * stationary[0] + math.cos(turn) * stationary[1],
                               atol=1.e-8)
    np.testing.assert_allclose(tuple(moving.z_dir), stationary[2], atol=1.e-8)


class RigidJointAdjustmentTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_full_native_twist_and_signed_gap_on_actual_tilted_frame(self):
        graph, moving, fixed, _ = full_fixture(rotation=(17, -26, 41))
        source, args = prepare_rigid_joint(graph, moving.id, fixed.id, mode='full', offset=(1, -2, 4), angle=-75)
        token = Feature.create('Adjusted joint', RIGID_JOINT_KIND, args, source)
        changed = graph.inserting(len(graph.features), (token,))
        self.assertIn(token.id, changed.results, changed.blocked)
        assert_adjusted(self, changed, (moving, fixed), (1, -2, 4), -75)
        old, new = graph.latest_solid.solids(), changed.latest_solid.solids()
        self.assertTrue(new[0].is_same(old[0]))
        for after, before in zip(new[1:], old[1:], strict=True):
            self.assertTrue(after.wrapped.IsPartner(before.wrapped))
            self.assertAlmostEqual(after.volume, before.volume)
        changed.set_parameters({'fixed_x': '9', 'spin': '19'})
        assert_adjusted(self, changed, (moving, fixed), (1, -2, 4), -75)

    def test_adjust_either_joint_keeps_independent_sibling_and_resets_defaults(self):
        original, a, b, first, second = normalized_fixture()
        reference = original.latest_solid.solids()
        changed = edit_rigid_joint_target(original, first.id, (3, -4, 5), 0)
        assert_adjusted(self, changed, a, (3, -4, 5), 0)
        assert_joined(self, changed, b)
        np.testing.assert_allclose(tuple(changed.latest_solid.solids()[3].center()), tuple(reference[3].center()),
                                   atol=1.e-8)
        rotated = edit_rigid_joint_target(changed, second.id, (-2, 3, 5), 90)
        assert_adjusted(self, rotated, b, (-2, 3, 5), 90)
        assert_adjusted(self, rotated, a, (3, -4, 5), 0)
        self.assertTrue(rotated.latest_solid.solids()[1].is_same(changed.latest_solid.solids()[1]))
        self.assertEqual(rotated.body_names[rotated.latest_solid_id], original.body_names[original.latest_solid_id])
        self.assertEqual([entry.id for entry in original.features], [entry.id for entry in rotated.features])
        reset = edit_rigid_joint_target(rotated, second.id, (0, 0, 0), 360.)
        self.assertFalse(JOINT_TARGET_KEYS.intersection(reset.features[-1].parameters))
        assert_joined(self, reset, b)
        self.assertIs(edit_rigid_joint_target(reset, second.id, (0, 0, 0), 0), reset)

    def test_aligned_refuses_twist_and_invalid_values_without_mutation(self):
        original, _, _, first, second = normalized_fixture()
        state = original.to_data()
        with self.assertRaisesRegex(ValueError, 'requires Full Frame'):
            edit_rigid_joint_target(original, first.id, (0, 0, 0), 1)
        for offset in ((1e8, 0, 0), (0, 1), (True, 0, 0), (0, 0, float('nan'))):
            with self.assertRaisesRegex(ValueError, 'three finite'):
                edit_rigid_joint_target(original, second.id, offset, 0)
        for angle in (361., True, None, float('inf')):
            with self.assertRaisesRegex(ValueError, 'relative joint angle'):
                edit_rigid_joint_target(original, second.id, (0, 0, 0), angle)
        self.assertEqual(original.to_data(), state)

    def test_v15_guard_in_live_undo_redo_and_plain_multi_file_stays_v14(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            a, b, first, second = compatibility_fixtures(directory)
            for state in ('live', 'undo', 'redo'):
                path = directory / f'{state}-v15.fcad'
                with ZipFile(path) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 15)
                _, _, _, current, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
                graph = current if state == 'live' else FeatureGraph.from_data(history[state][-1])
                assert_joined(self, graph, a)
                assert_adjusted(self, graph, b, (2, -3, 5), 60)
                with self.assertRaisesRegex(ValueError, 'target adjustment data version'):
                    load_snapshot(directory / f'{state}-forced-v14.fcad')
            plain = edit_rigid_joint_target(graph, second.id, (0, 0, 0), 0)
            older = directory / 'plain-v14.fcad'
            save_snapshot(older, plain.latest_solid, [], [], feature_graph=plain)
            with ZipFile(older) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 14)
            for joint, removed, offset, angle in [(first, second, (1, 2, 3), 0), (second, first, (0, 0, 0), 23)]:
                plain_single = plain.without_features(plain.deletion_order(removed.id))
                adjusted_single = edit_rigid_joint_target(plain_single, joint.id, offset, angle)
                self.assertEqual(len(JOINT_TARGET_KEYS.intersection(adjusted_single.features[-1].parameters)), 1)
                single = directory / f'{joint.id}-v15.fcad'
                save_snapshot(single, adjusted_single.latest_solid, [], [], feature_graph=adjusted_single)
                with ZipFile(single) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 15)
                _, _, _, restored = load_snapshot(single, include_feature_graph=True)
                assert_adjusted(self, restored, a if joint.id == first.id else b, offset, angle)


    def test_timeline_edit_preview_is_nonpickable_and_cancel_and_undo_are_clean(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        graph, a, b, first, second = normalized_fixture()
        manager.install_parametric_graph(graph)
        manager.document_units = 'in'
        name = 'rigid_joint_adjustment_preview'

        def adjust(dialog):
            self.assertFalse(dialog.moving.isEnabled())
            self.assertFalse(dialog.stationary.isEnabled())
            self.assertFalse(dialog.mode.isEnabled())
            dialog.offsets[2].setValue(.5)
            dialog.angle.setValue(60)
            self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
            dialog.preview.setChecked(True)
            self.assertIn(name, scene.actors, dialog.message.text())
            actor = scene.actors[name]
            self.assertFalse(actor.GetPickable())
            candidate = dialog.candidate
            assert_adjusted(self, candidate, b, (0, 0, 12.7), 60)
            expected = candidate.latest_solid.solids()[3].bounding_box()
            vertices = actor.GetMapper().GetInput()
            low, high = np.asarray(tuple(expected.min)), np.asarray(tuple(expected.max))
            actual = vertices.GetBounds()
            np.testing.assert_allclose([actual[0], actual[2], actual[4]], low, atol=1.e-5)
            np.testing.assert_allclose([actual[1], actual[3], actual[5]], high, atol=1.e-5)
            self.assertIs(manager.parametric_graph, graph)

        def reject(dialog):
            adjust(dialog)
            return QtWidgets.QDialog.Rejected

        def apply(dialog):
            adjust(dialog)
            return QtWidgets.QDialog.Accepted

        editor = owner.timeline_feature_editor(second, graph)
        with patch.object(RigidJointDialog, 'exec', new=reject):
            self.assertFalse(editor())
        self.assertNotIn(name, scene.actors)
        self.assertIs(manager.parametric_graph, graph)
        with patch.object(RigidJointDialog, 'exec', new=apply):
            self.assertTrue(editor())
        self.assertNotIn(name, scene.actors)
        assert_joined(self, manager.parametric_graph, a)
        assert_adjusted(self, manager.parametric_graph, b, (0, 0, 12.7), 60)
        self.assertTrue(manager.undo_solid())
        assert_joined(self, manager.parametric_graph, b)
        self.assertTrue(manager.redo_solid())
        assert_adjusted(self, manager.parametric_graph, b, (0, 0, 12.7), 60)

        aligned = next(entry for entry in manager.parametric_graph.features if entry.id == first.id)

        def confirm_aligned_ui(dialog):
            self.assertFalse(dialog.angle.isEnabled())
            return QtWidgets.QDialog.Rejected

        with patch.object(RigidJointDialog, 'exec', new=confirm_aligned_ui):
            self.assertFalse(owner.timeline_feature_editor(aligned, manager.parametric_graph)())
