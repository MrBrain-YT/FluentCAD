"""Capture and solve a real relative As-Built rigid constraint without initial snap."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from test_rigid_joint_full import fixture
from test_slider_joint import fixture as older_slider_fixture, with_slider
from UI.main.content import LayoutManager
from UI.main.rigid_joint_dialog import RigidJointDialog
from UI.model.ActionManager import ActionManager
from UI.model.as_built_pose import AS_BUILT_RELATIVE_POSE
from UI.model.component_graph import AS_BUILT_JOINT_KIND
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import (JOINT_FACE_CENTER, JOINT_PLANE_METHOD, live_joint_frame,
                                   prepare_joint_face_center, prepare_joint_offset)
from UI.model.rigid_joint import drive_slider_joint, prepare_as_built_joint
from UI.model.snapshot import load_snapshot, save_snapshot


def build_fixture():
    graph, moving, fixed, ownership = fixture(rotation=(17, -26, 41))
    graph = prepare_joint_offset(graph, moving.id, (-3, 4, 1), angle=-16., flip=True)
    graph = prepare_joint_offset(graph, fixed.id, (2, -5, 7), angle=39.)
    return graph, moving, fixed, ownership


def jointed(graph, mover, fixed):
    source, args = prepare_as_built_joint(graph, mover.id, fixed.id)
    joint = Feature.create('As-Built Rigid Joint', AS_BUILT_JOINT_KIND, args, source)
    candidate = graph.inserting(len(graph.features), (joint,))
    if joint.id not in candidate.results:
        raise AssertionError(candidate.blocked[joint.id])
    return candidate, joint


def world_basis(frame):
    return np.asarray([tuple(getattr(frame, attr)) for attr in ('x_dir', 'y_dir', 'z_dir')]).T


def check_follow(case, original, updated, mover, fixed):
    old_moving, old_fixed = (live_joint_frame(original, entry.id) for entry in (mover, fixed))
    new_moving, new_fixed = (live_joint_frame(updated, entry.id) for entry in (mover, fixed))
    case.assertIsNotNone(new_moving)
    case.assertIsNotNone(new_fixed)
    old_stationary_basis = world_basis(old_fixed)
    new_stationary_basis = world_basis(new_fixed)
    stationary_motion = new_stationary_basis @ old_stationary_basis.T
    old_stationary_point, current_stationary_point = (np.asarray(tuple(item.origin)) for item in (old_fixed, new_fixed))
    expected = current_stationary_point + stationary_motion @ (np.asarray(tuple(old_moving.origin)) - old_stationary_point)
    np.testing.assert_allclose(tuple(new_moving.origin), expected, atol=1.e-8)
    np.testing.assert_allclose(world_basis(new_moving), stationary_motion @ world_basis(old_moving), atol=1.e-8)
    bodies1, bodies2 = original.latest_solid.solids(), updated.latest_solid.solids()
    for i in (1, 2):
        expected = current_stationary_point + stationary_motion @ (np.asarray(tuple(bodies1[i].center())) - old_stationary_point)
        np.testing.assert_allclose(tuple(bodies2[i].center()), expected, atol=1.e-8)
        case.assertAlmostEqual(bodies2[i].volume, bodies1[i].volume)


def archives(directory):
    base, mover, fixed, _ = build_fixture()
    captured, joint = jointed(base, mover, fixed)
    as_built = captured.features[-1]
    captured.set_parameters({'fixed_x': '12', 'spin': '-8'})
    older, older_moving, older_fixed, _ = older_slider_fixture()
    slider, _ = with_slider(older, older_moving, older_fixed, 3.)
    for state in ('live', 'undo', 'redo'):
        selected = captured if state == 'live' else base
        file = directory / f'{state}-v20.fcad'
        save_snapshot(file, selected.latest_solid, [], [], feature_graph=selected,
                      graph_history={'undo': [slider.to_data(), *([captured.to_data()] if state == 'undo' else [])],
                                     'redo': [captured.to_data()] if state == 'redo' else []})
        with ZipFile(file) as archive, ZipFile(directory / f'{state}-forced-v19.fcad', 'w') as downgrade:
            for name in archive.namelist():
                value = archive.read(name)
                if name == 'manifest.json':
                    value = json.dumps({**json.loads(value), 'version': 19})
                downgrade.writestr(name, value)
    return base, mover, fixed, as_built


class AsBuiltJointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_capture_keeps_the_same_authored_shape_and_noncoaxial_relative_frames(self):
        graph, mover, fixed, _ = build_fixture()
        first, second = (live_joint_frame(graph, entry.id) for entry in (mover, fixed))
        self.assertGreater((first.origin - second.origin).length, 10.)
        self.assertGreater((first.z_dir - second.z_dir).length, .5)
        result, feature = jointed(graph, mover, fixed)
        self.assertIs(result.results[feature.id], graph.latest_solid)
        self.assertIs(result.latest_solid, graph.latest_solid)
        params = feature.parameters
        relative = params[AS_BUILT_RELATIVE_POSE]
        self.assertNotIn('target_angle', params)
        self.assertNotIn('target_offset', params)
        stationary = world_basis(second)
        np.testing.assert_allclose(relative['origin'], stationary.T @ np.asarray(tuple(first.origin - second.origin)),
                                   atol=1.e-8)
        np.testing.assert_allclose(relative['x_dir'], stationary.T @ np.asarray(tuple(first.x_dir)), atol=1.e-8)
        np.testing.assert_allclose(relative['z_dir'], stationary.T @ np.asarray(tuple(first.z_dir)), atol=1.e-8)
        check_follow(self, graph, result, mover, fixed)

    def test_actual_stationary_upstream_rotation_translation_and_downstream_reuse(self):
        base, mover, fixed, _ = build_fixture()
        result, joint = jointed(base, mover, fixed)
        datum = Feature.create('Derived moving plane', 'datum_plane',
                               {'method': JOINT_PLANE_METHOD, 'origin_id': mover.id}, joint.id)
        with_datum = result.inserting(len(result.features), (datum,))
        initial_stationary = live_joint_frame(base, fixed.id)
        with_datum.set_parameters({'fixed_x': '12', 'spin': '-8'})
        self.assertGreater(np.linalg.norm(world_basis(initial_stationary) - world_basis(live_joint_frame(with_datum, fixed.id))), .3)
        self.assertGreater((initial_stationary.origin - live_joint_frame(with_datum, fixed.id).origin).length, 1.)
        check_follow(self, base, with_datum, mover, fixed)
        raw_at_new_pose = with_datum.without_features(with_datum.deletion_order(joint.id))
        self.assertTrue(with_datum.latest_solid.solids()[0].is_same(raw_at_new_pose.latest_solid.solids()[0]))
        for old, new in zip(raw_at_new_pose.latest_solid.solids()[1:], with_datum.latest_solid.solids()[1:], strict=True):
            self.assertTrue(old.wrapped.IsPartner(new.wrapped))
        attached = live_joint_frame(with_datum, mover.id)
        projected = with_datum.results[datum.id]
        np.testing.assert_allclose(tuple(projected.origin), tuple(attached.origin), atol=1.e-8)
        np.testing.assert_allclose(world_basis(projected), world_basis(attached), atol=1.e-8)

    def test_unsupported_root_world_axes_shared_ownership_and_malformed_capture_rejected(self):
        raw, moving, stationary, _ = fixture(lock=False)
        with self.assertRaisesRegex(ValueError, 'Body-Attached X'):
            prepare_as_built_joint(raw, moving.id, stationary.id)
        base, moving, stationary, ownership = build_fixture()
        constrained, joint = jointed(base, moving, stationary)
        with self.assertRaisesRegex(ValueError, 'cannot share'):
            prepare_as_built_joint(constrained, moving.id, stationary.id)
        payload = joint.parameters[AS_BUILT_RELATIVE_POSE]
        forged = replace(joint, parameters={**joint.parameters, AS_BUILT_RELATIVE_POSE:
                         {**payload, 'x_dir': payload['z_dir']}})
        with self.assertRaisesRegex(ValueError, 'unit and orthogonal'):
            constrained.replacing(forged)
        source = joint.input_id
        replacement = Feature.create('Lost ownership', 'component_assign',
                                     {'body_ids': ownership.parameters['body_ids'][1:], 'destination': None}, source)
        stale = constrained.inserting(len(constrained.features) - 1, (replacement,))
        self.assertNotIn(joint.id, stale.results)
        self.assertIn('ownership changed', stale.blocked[joint.id])

    def test_independent_slider_remains_drivable_without_moving_as_built_pair(self):
        raw, sliding, rail, _ = older_slider_fixture(tilt=(17, 19, -31))
        body = raw.latest_solid

        def center(index, title):
            planar = max(body.solids()[index].faces(), key=lambda item: item.normal_at().Z)
            position = next(i for i, face in enumerate(body.faces()) if face.is_same(planar))
            origin_source, arguments = prepare_joint_face_center(raw, position)
            return Feature.create(title, JOINT_FACE_CENTER, arguments, origin_source)

        moving, fixed = center(4, 'As-Built component'), center(3, 'As-Built base')
        base = raw.inserting(len(raw.features), (moving, fixed))
        base = prepare_joint_offset(base, moving.id, (0, 0, 0), body_attached=True)
        base = prepare_joint_offset(base, fixed.id, (0, 0, 0), body_attached=True)
        first, slider = with_slider(base, sliding, rail, 12.)
        combined, as_built = jointed(first, moving, fixed)
        self.assertIs(combined.latest_solid, first.latest_solid)
        moved = drive_slider_joint(combined, slider.id, -18.)
        before, after = combined.latest_solid.solids(), moved.latest_solid.solids()
        self.assertTrue(after[3].is_same(before[3]))
        self.assertTrue(after[4].is_same(before[4]))
        self.assertFalse(after[1].is_same(before[1]))
        self.assertEqual(moved.latest_solid_id, as_built.id)
        self.assertEqual([entry.id for entry in moved.deletion_order(slider.id)], [slider.id])

    def test_reopen_live_undo_redo_and_strict_old_version_guard(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            base, mover, fixed, joint = archives(directory)
            for state in ('live', 'undo', 'redo'):
                path = directory / f'{state}-v20.fcad'
                with ZipFile(path) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 20)
                _, _, _, active, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
                replay = active if state == 'live' else FeatureGraph.from_data(history[state][-1])
                self.assertEqual(replay.latest_solid_id, joint.id)
                check_follow(self, base, replay, mover, fixed)
                with self.assertRaisesRegex(ValueError, 'As-Built Rigid Joint data version'):
                    load_snapshot(directory / f'{state}-forced-v19.fcad')

    def test_default_loader_refuses_malformed_as_built_relative_axes(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            archives(directory)
            invalid = directory / 'invalid-pose.fcad'
            with ZipFile(directory / 'live-v20.fcad') as archive, ZipFile(invalid, 'w') as output:
                for name in archive.namelist():
                    value = archive.read(name)
                    if name == 'manifest.json':
                        data = json.loads(value)
                        built = next(feature for feature in data['feature_graph']['features']
                                     if feature['kind'] == AS_BUILT_JOINT_KIND)
                        relative = built['parameters'][AS_BUILT_RELATIVE_POSE]
                        relative['x_dir'] = [0., 0., 0.]
                        value = json.dumps(data)
                    output.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'unit and orthogonal'):
                load_snapshot(invalid)

    def test_real_ui_cancel_and_commit_reuses_original_shape_and_undo_redo(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.report_status = Mock()
        owner.panel_inputs = Mock(active_dialog=None)
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = owner.action_manager = ActionManager(plotter)
        document, moving, fixed, _ = build_fixture()
        manager.install_parametric_graph(document)
        original = manager.current_part

        def choose(dialog, result):
            self.assertEqual(dialog.windowTitle(), 'As-Built Rigid Joint')
            self.assertTrue(dialog.as_built)
            self.assertIsNone(dialog.angle)
            self.assertIsNone(dialog.travel)
            self.assertEqual(dialog.offsets, [])
            dialog.moving.setCurrentIndex(dialog.moving.findData(moving.id))
            dialog.stationary.setCurrentIndex(dialog.stationary.findData(fixed.id))
            self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
            self.assertFalse(dialog.preview.isEnabled())
            self.assertIs(dialog.candidate.latest_solid, original)
            self.assertIs(manager.parametric_graph, document)
            return result

        with patch.object(RigidJointDialog, 'exec', new=lambda dialog: choose(dialog, QtWidgets.QDialog.Rejected)):
            self.assertFalse(owner.create_as_built_joint())
        self.assertIs(manager.current_part, original)
        with patch.object(RigidJointDialog, 'exec', new=lambda dialog: choose(dialog, QtWidgets.QDialog.Accepted)):
            self.assertTrue(owner.create_as_built_joint())
        self.assertIs(manager.current_part, original)
        feature = manager.parametric_graph.features[-1]
        self.assertIsNone(owner.timeline_feature_editor(feature, manager.parametric_graph))
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(feature.id, manager.parametric_graph.results)
        self.assertTrue(manager.redo_solid())
        self.assertIn(feature.id, manager.parametric_graph.results)
        check_follow(self, document, manager.parametric_graph, moving, fixed)
