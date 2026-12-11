"""Full rigid frame alignment for body-attached native planar/circular centers."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import build123d as cad
import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.joint_origin_commands import JointOriginOffsetDialog, edit_joint_origin_offsets
from UI.main.rigid_joint_dialog import RigidJointDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import RIGID_JOINT_KIND, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import (JOINT_CIRCLE_CENTER, JOINT_FACE_CENTER, JOINT_PLANE_METHOD,
                                   live_joint_frame, prepare_joint_circle_center, prepare_joint_face_center,
                                   prepare_joint_offset, prepare_joint_reorientation)
from UI.model.rigid_joint import prepare_rigid_joint
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture(*, lock=True, rotation=(0, 0, 0)):
    root = Feature.create('Fixed Pad', 'primitive', {'type': 'box', 'dimensions': [6, 8, 10],
                                                    'position': ['fixed_x', 0, 0]})
    cylinder = Feature.create('Moving Cylinder', 'primitive', {'type': 'cylinder', 'dimensions': [3, 9],
                                                               'position': [30, 5, 2]}, root.id)
    payload = Feature.create('Payload', 'primitive', {'type': 'box', 'dimensions': [3, 5, 7],
                                                     'position': [27, 14, 5]}, cylinder.id)
    raw = FeatureGraph([root, cylinder, payload], {'fixed_x': '0', 'spin': str(rotation[2])})
    membership = raw.body_names[payload.id]
    holder = Feature.create('Holder', 'component_create', new_component_parameters('Holder'))
    assignment = Feature.create('Assign', 'component_assign',
                                {'body_ids': list(membership[1:]), 'destination': holder.id}, payload.id)
    fixed_transform = Feature.create('Tilt Fixed Body', 'move', {'body_targets': [membership[0]],
                                     'rotation': [rotation[0], rotation[1], 'spin']}, payload.id)
    graph = raw.inserting(3, (holder, assignment, fixed_transform))
    current = graph.latest_solid
    fixed_solid, moving_solid, _ = current.solids()
    right = max(fixed_solid.faces(), key=lambda f: f.normal_at().X)
    upper = max((edge for edge in moving_solid.edges() if edge.geom_type == cad.GeomType.CIRCLE),
                key=lambda edge: edge.arc_center.Z)
    side = next(i for i, face in enumerate(current.faces()) if face.is_same(right))
    rim = next(i for i, edge in enumerate(current.edges()) if edge.is_same(upper))
    source, moving_args = prepare_joint_circle_center(graph, rim)
    _, fixed_args = prepare_joint_face_center(graph, side)
    moving = Feature.create('Cylinder Origin', JOINT_CIRCLE_CENTER, moving_args, source)
    fixed = Feature.create('Pad Origin', JOINT_FACE_CENTER, fixed_args, source)
    graph = graph.inserting(len(graph.features), (moving, fixed))
    if lock:
        graph = prepare_joint_offset(graph, moving.id, (0, 0, 0), body_attached=True)
        graph = prepare_joint_offset(graph, fixed.id, (0, 0, 0), body_attached=True)
    return graph, moving, fixed, assignment


def joined(graph, moving, fixed):
    source, args = prepare_rigid_joint(graph, moving.id, fixed.id, mode='full')
    feature = Feature.create('Rigid Joint (Full Frame)', RIGID_JOINT_KIND, args, source)
    result = graph.inserting(len(graph.features), (feature,))
    if feature.id not in result.results:
        raise AssertionError(result.blocked[feature.id])
    return result, feature


def assert_frames(case, graph, moving, fixed):
    actual = live_joint_frame(graph, moving.id)
    expected = live_joint_frame(graph, fixed.id)
    case.assertIsNotNone(actual)
    case.assertIsNotNone(expected)
    for attr in ('origin', 'x_dir', 'y_dir', 'z_dir'):
        np.testing.assert_allclose(tuple(getattr(actual, attr)), tuple(getattr(expected, attr)), atol=1.e-8)
    np.testing.assert_allclose(np.cross(tuple(actual.x_dir), tuple(actual.y_dir)), tuple(actual.z_dir), atol=1.e-8)
    return actual


class RigidFullFrameTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_full_constraint_moves_real_payload_and_solves_when_root_seed_would_be_singular(self):
        graph, moving, fixed, _ = fixture()
        initial = live_joint_frame(graph, moving.id)
        target = live_joint_frame(graph, fixed.id)
        self.assertEqual(tuple(initial.x_dir), (1, 0, 0))
        self.assertEqual(tuple(initial.z_dir), (0, 0, 1))
        self.assertEqual(tuple(target.z_dir), (1, 0, 0))  # old root-X projection would become singular
        solved, joint = joined(graph, moving, fixed)
        anchored = assert_frames(self, solved, moving, fixed)
        self.assertEqual(solved.body_names[joint.id], graph.body_names[graph.latest_solid_id])
        before, after = graph.latest_solid.solids(), solved.latest_solid.solids()
        self.assertTrue(before[0].is_same(after[0]))
        for old, new in zip(before[1:], after[1:], strict=True):
            self.assertTrue(old.wrapped.IsPartner(new.wrapped))
            self.assertAlmostEqual(old.volume, new.volume)
            # +X→+Y, +Y→+Z, +Z→+X is the known right-handed target basis.
            x, y, z = tuple(old.center() - initial.origin)
            np.testing.assert_allclose(tuple(new.center()), np.asarray(tuple(anchored.origin)) + [z, x, y],
                                       atol=1.e-8)

    def test_arbitrary_frame_tilt_origin_edits_and_recomputed_downstream_datum(self):
        graph, moving, fixed, _ = fixture(rotation=(17, -26, 41))
        graph = prepare_joint_offset(graph, fixed.id, (2, -5, 7), angle=39., flip=True)
        graph = prepare_joint_offset(graph, moving.id, (-3, 4, 1), angle=-16., flip=True)
        solved, joint = joined(graph, moving, fixed)
        before = assert_frames(self, solved, moving, fixed)
        position = np.asarray(tuple(before.origin))
        before_body = np.asarray(tuple(solved.latest_solid.solids()[1].center()))
        datum = Feature.create('Dependant Datum', 'datum_plane',
                               {'method': JOINT_PLANE_METHOD, 'origin_id': moving.id}, joint.id)
        with_datum = solved.inserting(len(solved.features), (datum,))
        with_datum.set_parameters({'fixed_x': '11', 'spin': '19'})
        after = assert_frames(self, with_datum, moving, fixed)
        self.assertGreater(np.linalg.norm(position - np.asarray(tuple(after.origin))), 1.)
        self.assertGreater(np.linalg.norm(before_body - np.asarray(tuple(with_datum.latest_solid.solids()[1].center()))), 1.)
        for axis in ('origin', 'x_dir', 'y_dir', 'z_dir'):
            np.testing.assert_allclose(tuple(getattr(after, axis)), tuple(getattr(with_datum.results[datum.id], axis)),
                                       atol=1.e-8)

    def test_refuses_root_seed_edges_stale_ownership_and_secondary_joints(self):
        root, moving, fixed, assignment = fixture(lock=False)
        with self.assertRaisesRegex(ValueError, 'Body-Attached X'):
            prepare_rigid_joint(root, moving.id, fixed.id, mode='full')
        locked, moving, fixed, assignment = fixture()
        with self.assertRaisesRegex(ValueError, 'Switch off body-attached'):
            prepare_joint_reorientation(locked, moving.id, 0)
        solved, joint = joined(locked, moving, fixed)
        with self.assertRaisesRegex(ValueError, 'become unavailable'):
            prepare_joint_offset(solved, moving.id, (0, 0, 0), body_attached=False)
        first = next(i for i, f in enumerate(solved.features) if f.id == joint.id)
        transfer = Feature.create('Ownership removed', 'component_assign',
                                   {'body_ids': assignment.parameters['body_ids'][1:], 'destination': None}, joint.input_id)
        stale = solved.inserting(first, (transfer,))
        self.assertIn('ownership changed', stale.blocked[joint.id])
        with self.assertRaisesRegex(ValueError, 'already contains'):
            prepare_rigid_joint(solved, moving.id, fixed.id, mode='full')

    def test_same_v13_guard_for_body_lock_alone_and_live_undo_redo_full_joint(self):
        original, moving, fixed, _ = fixture(lock=False)
        locked, moving, fixed, _ = fixture()
        solved, joint = joined(locked, moving, fixed)
        with tempfile.TemporaryDirectory() as folder:
            for state in ('body-lock', 'live', 'undo', 'redo'):
                path = Path(folder) / f'{state}.fcad'
                active = solved if state == 'live' else locked
                save_snapshot(path, active.latest_solid, [], [], feature_graph=active,
                              graph_history={key: [solved.to_data()] if key == state else [] for key in ('undo', 'redo')})
                _, _, _, graph, histories = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
                selected = FeatureGraph.from_data(histories[state][0]) if state in ('undo', 'redo') else graph
                self.assertIsNotNone(selected.results[moving.id].body_x)
                if state != 'body-lock':
                    self.assertEqual(selected.latest_solid_id, joint.id)
                    assert_frames(self, selected, moving, fixed)
                self.assertEqual(selected.features[-1].parameters.get('mode'), None if state == 'body-lock' else 'full')
                invalid = Path(folder) / 'forced-v11.fcad'
                with ZipFile(path) as archive, ZipFile(invalid, 'w') as output:
                    for name in archive.namelist():
                        data = archive.read(name)
                        if name == 'manifest.json':
                            manifest = json.loads(data)
                            self.assertEqual(manifest['version'], 13)
                            data = json.dumps({**manifest, 'version': 11})
                        output.writestr(name, data)
                with self.assertRaisesRegex(ValueError, 'Rigid Joint data version'):
                    load_snapshot(invalid)
            plain = Path(folder) / 'plain.fcad'
            save_snapshot(plain, original.latest_solid, [], [], feature_graph=original)
            with ZipFile(plain) as archive:
                self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 11)

    def test_actual_full_mode_dialog(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        graph, moving, fixed, _ = fixture(lock=False)
        manager.install_parametric_graph(graph)

        def enable_lock(dialog):
            self.assertIsNotNone(dialog.body_lock)
            self.assertFalse(dialog.body_lock.isChecked())
            dialog.body_lock.setChecked(True)
            return QtWidgets.QDialog.Accepted

        with patch.object(JointOriginOffsetDialog, 'exec', new=enable_lock):
            self.assertTrue(edit_joint_origin_offsets(owner, moving.id))
            self.assertTrue(edit_joint_origin_offsets(owner, fixed.id))

        def select(dialog):
            dialog.moving.setCurrentIndex(dialog.moving.findData(moving.id))
            dialog.stationary.setCurrentIndex(dialog.stationary.findData(fixed.id))
            self.assertFalse(dialog.confirm.isEnabled())  # directions don't match in aligned mode
            dialog.mode.setCurrentIndex(dialog.mode.findData('full'))
            self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
            return QtWidgets.QDialog.Accepted

        with patch.object(RigidJointDialog, 'exec', new=select):
            self.assertTrue(owner.create_rigid_joint())
        assert_frames(self, manager.parametric_graph, moving, fixed)
        self.assertTrue(manager.undo_solid())
        self.assertTrue(manager.redo_solid())
        assert_frames(self, manager.parametric_graph, moving, fixed)
