"""Associative, identity-preserving aligned-frame assembly joint."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from test_joint_origin_direction import pick_axis
from test_joint_origin_offsets import simple_fixture

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.rigid_joint_dialog import RigidJointDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import (JOINT_ORIGIN, JOINT_PLANE_METHOD, live_joint_frame, prepare_joint_offset,
                                   prepare_joint_origin, prepare_joint_reorientation)
from UI.model.rigid_joint import RIGID_JOINT_KIND, prepare_rigid_joint
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture():
    fixed = Feature.create('Fixed', 'primitive', {'type': 'box', 'dimensions': [6, 6, 4],
                                                  'position': ['fixed_x', 0, 0]})
    pad = Feature.create('Moving', 'primitive', {'type': 'box', 'dimensions': [4, 4, 4],
                                                 'position': [30, 0, 6]}, fixed.id)
    payload = Feature.create('Payload', 'primitive', {'type': 'box', 'dimensions': [3, 3, 3],
                                                       'position': [30, 6, 6]}, pad.id)
    raw = FeatureGraph([fixed, pad, payload], {'fixed_x': '0'})
    holder = Feature.create('Moving Holder', 'component_create', new_component_parameters('Moving Holder'))
    members = raw.body_names[payload.id][1:]
    assign = Feature.create('Assign', 'component_assign', {'body_ids': list(members), 'destination': holder.id},
                            payload.id)
    base = raw.inserting(3, (holder, assign))
    shape = base.latest_solid

    def anchor(body, title):
        vertices = shape.solids()[body].vertices()
        chosen = max(vertices, key=lambda v: tuple(v.center()))
        i = next(i for i, vertex in enumerate(shape.vertices()) if vertex.is_same(chosen))
        source, args = prepare_joint_origin(base, i)
        return Feature.create(title, JOINT_ORIGIN, args, source)

    moving, stationary = anchor(1, 'Moving Origin'), anchor(0, 'Fixed Origin')
    graph = base.inserting(len(base.features), (moving, stationary))
    return graph, moving, stationary, holder, assign


def joined(graph, moving, stationary):
    source, args = prepare_rigid_joint(graph, moving.id, stationary.id)
    feature = Feature.create('Rigid Joint (Aligned Frames)', RIGID_JOINT_KIND, args, source)
    result = graph.inserting(len(graph.features), (feature,))
    if feature.id not in result.results:
        raise AssertionError(result.blocked[feature.id])
    return result, feature


def compatibility_fixtures(directory):
    old, ori, _ = simple_fixture()
    v12 = prepare_joint_reorientation(old, ori.id, pick_axis(old, 1))
    base, moving, fixed, _, _ = fixture()
    current, joint = joined(base, moving, fixed)
    for state in ('live', 'undo', 'redo'):
        source = directory / f'{state}-v13.fcad'
        active = current if state == 'live' else base
        save_snapshot(source, active.latest_solid, [], [], feature_graph=active,
                      graph_history={'undo': [v12.to_data(), *([current.to_data()] if state == 'undo' else [])],
                                     'redo': [current.to_data()] if state == 'redo' else []})
        with ZipFile(source) as archive, ZipFile(directory / f'{state}-forced-v12.fcad', 'w') as downgrade:
            for name in archive.namelist():
                content = archive.read(name)
                if name == 'manifest.json':
                    content = json.dumps({**json.loads(content), 'version': 12})
                downgrade.writestr(name, content)
    return joint.id


class RigidJointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_exact_owned_subset_and_earlier_parameter_and_offset_edits(self):
        base, moving, fixed, _, _ = fixture()
        graph, joint = joined(base, moving, fixed)
        before = base.latest_solid.solids()
        after = graph.latest_solid.solids()
        bodies = graph.body_names[joint.id]
        self.assertEqual(bodies, base.body_names[base.latest_solid_id])
        self.assertTrue(after[0].is_same(before[0]))
        self.assertEqual([body.volume for body in after], [body.volume for body in before])
        self.assertEqual(graph.latest_solid_id, joint.id)
        displacement = np.asarray(tuple(base.results[fixed.id].frame.origin - base.results[moving.id].frame.origin))
        self.assertGreater(np.linalg.norm(displacement), 1.)
        for original, translated in zip(before[1:], after[1:], strict=True):
            np.testing.assert_allclose(tuple(translated.center()), np.asarray(tuple(original.center())) + displacement)
        np.testing.assert_allclose(tuple(live_joint_frame(graph, moving.id).origin),
                                   tuple(live_joint_frame(graph, fixed.id).origin))
        self.assertNotIn('translation', joint.parameters)
        # Regenerate exact upstream geometry; the rigid relation resolves again.
        graph.set_parameters({'fixed_x': '-7'})
        np.testing.assert_allclose(tuple(graph.latest_solid.solids()[1].center()),
                                   np.asarray(tuple(after[1].center())) + [-7, 0, 0], atol=1.e-8)
        offset = prepare_joint_offset(graph, fixed.id, (-3, 2, 1))
        np.testing.assert_allclose(tuple(offset.latest_solid.solids()[1].center()),
                                   np.asarray(tuple(graph.latest_solid.solids()[1].center())) + [-3, 2, 1], atol=1.e-8)
        np.testing.assert_allclose(tuple(live_joint_frame(offset, moving.id).origin),
                                   tuple(live_joint_frame(offset, fixed.id).origin), atol=1.e-8)

    def test_coincident_origins_create_a_constraint_without_unnecessary_geometry_change(self):
        graph, moving, fixed, _, _ = fixture()
        difference = live_joint_frame(graph, moving.id).origin - live_joint_frame(graph, fixed.id).origin
        aligned = prepare_joint_offset(graph, fixed.id, tuple(difference))
        updated, feature = joined(aligned, moving, fixed)
        self.assertIs(updated.latest_solid, aligned.latest_solid)
        next_offset = tuple(difference + live_joint_frame(graph, moving.id).x_dir * 5.)
        edited = prepare_joint_offset(updated, fixed.id, next_offset)
        self.assertEqual(edited.latest_solid_id, feature.id)
        before = tuple(updated.latest_solid.solids()[1].center())
        after = tuple(edited.latest_solid.solids()[1].center())
        np.testing.assert_allclose(np.asarray(after) - before, (5, 0, 0), atol=1.e-8)

    def test_guards_no_rotation_second_joint_or_later_solids(self):
        base, moving, fixed, holder, assignment = fixture()
        with self.assertRaisesRegex(ValueError, 'two different'):
            prepare_rigid_joint(base, moving.id, moving.id)
        with self.assertRaisesRegex(ValueError, 'different independent root occurrence'):
            prepare_rigid_joint(base, fixed.id, moving.id)
        flipped = prepare_joint_offset(base, fixed.id, (0, 0, 0), flip=True)
        with self.assertRaisesRegex(ValueError, 'does not rotate'):
            prepare_rigid_joint(flipped, moving.id, fixed.id)
        graph, joint = joined(base, moving, fixed)
        with self.assertRaisesRegex(ValueError, 'cannot share'):
            prepare_rigid_joint(graph, moving.id, fixed.id)
        with self.assertRaisesRegex(ValueError, 'would become unavailable'):
            prepare_joint_offset(graph, fixed.id, (0, 0, 0), flip=True)
        duplicate = Feature.create('Cycle', RIGID_JOINT_KIND, joint.parameters, joint.id)
        invalid = graph.inserting(len(graph.features), (duplicate,))
        self.assertNotIn(duplicate.id, invalid.results)
        self.assertIn('same pre-assembly solid aggregate', invalid.blocked[duplicate.id])
        late = Feature.create('Later Move', 'move', {'translation': [2, 0, 0]}, graph.latest_solid_id)
        with self.assertRaisesRegex(ValueError, 'Suppress or remove'):
            graph.inserting(len(graph.features), (late,))
        shifted = graph.with_suppression([joint.id], True)
        self.assertEqual(shifted.latest_solid_id, base.latest_solid_id)
        restored = shifted.with_suppression([joint.id], False)
        self.assertEqual(restored.latest_solid_id, joint.id)
        # Add a valid solid after suppression, then refuse unsuppression
        # instead of accepting a branch which would bypass the relationship.
        late = replace(late, input_id=shifted.latest_solid_id)
        edit = shifted.inserting(len(shifted.features), (late,))
        self.assertEqual(edit.latest_solid_id, late.id)
        with self.assertRaisesRegex(ValueError, 'Suppress or remove'):
            edit.with_suppression([joint.id], False)
        earlier_solid = Feature.create('Branched source', 'move', {'translation': [2, 0, 0]}, base.latest_solid_id)
        stale = graph.inserting(len(graph.features) - 1, (earlier_solid,))
        self.assertIn('no longer follows the current solid', stale.blocked[joint.id])
        self.assertEqual(stale.latest_solid_id, earlier_solid.id)
        self_ref = replace(joint, parameters={**joint.parameters, 'stationary': joint.id})
        with self.assertRaisesRegex(ValueError, 'dependency is missing or occurs later'):
            graph.replacing(self_ref)
        invalid_scope = Feature.create('Changed earlier ownership', 'component_assign',
                                       {'body_ids': [assignment.parameters['body_ids'][1]], 'destination': None},
                                       base.latest_solid_id)
        earlier = graph.inserting(len(graph.features) - 1, (invalid_scope,))
        self.assertNotIn(joint.id, earlier.results)
        self.assertIn('ownership changed', earlier.blocked[joint.id])
        self.assertEqual(earlier.latest_solid_id, base.latest_solid_id)

    def test_downstream_datum_tracks_exact_solved_anchor_and_stale_dependencies(self):
        base, moving, fixed, _, _ = fixture()
        graph, joint = joined(base, moving, fixed)
        plane = Feature.create('Plane on joined component', 'datum_plane',
                               {'method': JOINT_PLANE_METHOD, 'origin_id': moving.id}, joint.id)
        with_plane = graph.inserting(len(graph.features), (plane,))
        np.testing.assert_allclose(tuple(with_plane.results[plane.id].origin),
                                   tuple(live_joint_frame(graph, fixed.id).origin), atol=1.e-8)
        blocked = with_plane.with_suppression([fixed.id], True)
        self.assertNotIn(joint.id, blocked.results)
        self.assertNotIn(plane.id, blocked.results)
        self.assertEqual(blocked.latest_solid_id, base.latest_solid_id)

    def test_actual_construct_dialog_cancel_commit_undo_and_redo(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        graph, moving, fixed, _, _ = fixture()
        manager.install_parametric_graph(graph)
        with patch.object(RigidJointDialog, 'exec', new=lambda _self: QtWidgets.QDialog.Rejected):
            self.assertFalse(owner.create_rigid_joint())
        self.assertIs(manager.parametric_graph, graph)

        def select(dialog):
            dialog.moving.setCurrentIndex(dialog.moving.findData(moving.id))
            dialog.stationary.setCurrentIndex(dialog.stationary.findData(fixed.id))
            self.assertTrue(dialog.confirm.isEnabled())
            return QtWidgets.QDialog.Accepted

        with patch.object(RigidJointDialog, 'exec', new=select):
            self.assertTrue(owner.create_rigid_joint())
        feature = manager.parametric_graph.features[-1]
        self.assertEqual(feature.kind, RIGID_JOINT_KIND)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.latest_solid_id, feature.id)

    def test_v13_live_undo_redo_and_unsupported_downgrade(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            identity = compatibility_fixtures(directory)
            for state in ('live', 'undo', 'redo'):
                file = directory / f'{state}-v13.fcad'
                with ZipFile(file) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 13)
                _, _, _, loaded, history = load_snapshot(file, include_feature_graph=True, include_graph_history=True)
                graph = loaded if state == 'live' else FeatureGraph.from_data(history[state][-1])
                self.assertEqual(graph.latest_solid_id, identity)
                with self.assertRaisesRegex(ValueError, 'aligned Rigid Joint data version'):
                    load_snapshot(directory / f'{state}-forced-v12.fcad')
