"""Native single-axis hinge with a separate driven rotational state."""

from dataclasses import replace
import json
import math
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
from UI.main.rigid_joint_dialog import RigidJointDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import REVOLUTE_JOINT_KIND, RIGID_JOINT_KIND, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import (JOINT_CIRCLE_CENTER, JOINT_ORIGIN, live_joint_frame, prepare_joint_circle_center,
                                   prepare_joint_offset, prepare_joint_origin)
from UI.model.rigid_joint import (REVOLUTE_DRIVE_ANGLE, drive_revolute_joint, prepare_revolute_joint,
                                  prepare_rigid_joint)
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture(*, tilt=(0, 0, 0), lock=True):
    features = []
    pieces = [('Sleeve', 'cylinder', [6, 6], [0, 0, 0]),
              ('Shaft', 'cylinder', [3, 4], ['shift', 0, '5 + lift']),
              ('Eccentric Payload', 'box', [2, 3, 4], [7, 4, 5]),
              ('Fixed Sibling', 'box', [3, 3, 3], [50, 50, 4]),
              ('Moving Sibling', 'box', [4, 4, 4], [70, 50, 4])]
    for label, kind, size, position in pieces:
        features.append(Feature.create(label, 'primitive', {'type': kind, 'dimensions': size, 'position': position},
                                       features[-1].id if features else None))
    bare = FeatureGraph(features, {'shift': '0', 'lift': '0'})
    raw_id = features[-1].id
    body_ids = bare.body_names[raw_id]
    for name, members in (('Moving Hinge', body_ids[1:3]), ('Rigid Sibling', body_ids[4:])):
        component = Feature.create(name, 'component_create', new_component_parameters(name))
        assign = Feature.create('Assign ' + name, 'component_assign',
                               {'body_ids': list(members), 'destination': component.id}, raw_id)
        features.extend((component, assign))
    if any(tilt):
        features.append(Feature.create('Tilt Assembly', 'move',
                                       {'rotation': list(tilt), 'body_targets': list(body_ids)}, raw_id))
    graph = FeatureGraph(features, bare.parameters, previous=bare)
    shape = graph.latest_solid
    bodies = shape.solids()
    pairs = [(stable, moving) for stable in bodies[0].edges() if stable.geom_type == cad.GeomType.CIRCLE
             for moving in bodies[1].edges() if moving.geom_type == cad.GeomType.CIRCLE]
    fixed_edge, moving_edge = min(pairs, key=lambda pair: (pair[0].arc_center - pair[1].arc_center).length)

    def circle(edge, name):
        index = next(i for i, candidate in enumerate(shape.edges()) if candidate.is_same(edge))
        source, args = prepare_joint_circle_center(graph, index)
        return Feature.create(name, JOINT_CIRCLE_CENTER, args, source)

    def vertex(index, name):
        ref = max(bodies[index].vertices(), key=lambda vertex: tuple(vertex.center()))
        choice = next(i for i, point in enumerate(shape.vertices()) if point.is_same(ref))
        source, args = prepare_joint_origin(graph, choice)
        return Feature.create(name, JOINT_ORIGIN, args, source)

    moving, fixed = circle(moving_edge, 'Moving Axis'), circle(fixed_edge, 'Stationary Axis')
    sibling = (vertex(4, 'Unrelated Moving'), vertex(3, 'Unrelated Fixed'))
    graph = graph.inserting(len(graph.features), (moving, fixed, *sibling))
    if lock:
        for origin in (moving, fixed):
            graph = prepare_joint_offset(graph, origin.id, (0, 0, 0), body_attached=True)
    return graph, moving, fixed, sibling


def with_hinge(graph, moving, fixed, angle=0.):
    source, args = prepare_revolute_joint(graph, moving.id, fixed.id, angle=angle)
    feature = Feature.create('Revolute Joint', REVOLUTE_JOINT_KIND, args, source)
    updated = graph.inserting(len(graph.features), (feature,))
    if feature.id not in updated.results:
        raise AssertionError(updated.blocked[feature.id])
    return updated, feature


def with_rigid(graph, pair):
    source, args = prepare_rigid_joint(graph, pair[0].id, pair[1].id, offset=(0., 4., 0.))
    feature = Feature.create('Unrelated Rigid', RIGID_JOINT_KIND, args, source)
    updated = graph.inserting(len(graph.features), (feature,))
    if feature.id not in updated.results:
        raise AssertionError(updated.blocked[feature.id])
    return updated, feature


def assert_pose(case, base, solved, moving, fixed, degrees):
    original = live_joint_frame(base, moving.id)
    current = live_joint_frame(solved, moving.id)
    pivot = live_joint_frame(solved, fixed.id)
    case.assertIsNotNone(current)
    case.assertIsNotNone(pivot)
    np.testing.assert_allclose(tuple(current.origin), tuple(original.origin), atol=1.e-8)
    np.testing.assert_allclose(tuple(current.origin), tuple(pivot.origin), atol=1.e-8)
    np.testing.assert_allclose(tuple(current.z_dir), tuple(pivot.z_dir), atol=1.e-8)
    turn = math.radians(degrees)
    x, y = np.asarray(tuple(original.x_dir)), np.asarray(tuple(original.y_dir))
    np.testing.assert_allclose(tuple(current.x_dir), math.cos(turn) * x + math.sin(turn) * y, atol=1.e-8)
    np.testing.assert_allclose(tuple(current.y_dir), -math.sin(turn) * x + math.cos(turn) * y, atol=1.e-8)
    old = np.asarray(tuple(base.latest_solid.solids()[2].center()))
    new = np.asarray(tuple(solved.latest_solid.solids()[2].center()))
    p, normal = np.asarray(tuple(pivot.origin)), np.asarray(tuple(pivot.z_dir))
    delta = old - p
    expected = delta * math.cos(turn) + np.cross(normal, delta) * math.sin(turn)
    expected += normal * np.dot(normal, delta) * (1. - math.cos(turn))
    np.testing.assert_allclose(new, p + expected, atol=1.e-8)


def archives(directory):
    base, moving, fixed, sibling = fixture()
    rigid, _ = with_rigid(base, sibling)
    driven, hinge = with_hinge(rigid, moving, fixed, -60.)
    for state in ('live', 'undo', 'redo'):
        active = driven if state == 'live' else rigid
        src = directory / f'{state}-v16.fcad'
        save_snapshot(src, active.latest_solid, [], [], feature_graph=active,
                      graph_history={key: [driven.to_data()] if key == state else [] for key in ('undo', 'redo')})
        with ZipFile(src) as archive, ZipFile(directory / f'{state}-forced-v15.fcad', 'w') as downgrade:
            for name in archive.namelist():
                content = archive.read(name)
                if name == 'manifest.json':
                    content = json.dumps({**json.loads(content), 'version': 15})
                downgrade.writestr(name, content)
    return rigid, moving, fixed, hinge


class RevoluteJointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_exact_axis_with_positive_negative_and_zero_absolute_drives(self):
        for tilt in ((0, 0, 0), (32, -18, 45)):
            base, moving, fixed, _ = fixture(tilt=tilt)
            initial, feature = with_hinge(base, moving, fixed)
            self.assertIs(initial.latest_solid, base.latest_solid)
            self.assertEqual(feature.parameters[REVOLUTE_DRIVE_ANGLE], 0.)
            for angle in (43.5, -75, 180, 360.):
                driven = drive_revolute_joint(initial, feature.id, angle)
                assert_pose(self, base, driven, moving, fixed, angle)
                before, after = base.latest_solid.solids(), driven.latest_solid.solids()
                self.assertTrue(all(after[i].is_same(before[i]) for i in (0, 3, 4)))
                for i in (1, 2):
                    self.assertTrue(after[i].wrapped.IsPartner(before[i].wrapped))
                    self.assertAlmostEqual(after[i].volume, before[i].volume)
                self.assertEqual(driven.body_names[driven.latest_solid_id], base.body_names[base.latest_solid_id])
                self.assertNotIn('target_offset', driven.features[-1].parameters)
                initial = driven

    def test_coincident_native_axes_and_no_other_motion_or_foreign_ownership(self):
        plain, moving, fixed, _ = fixture(lock=False)
        with self.assertRaisesRegex(ValueError, 'Body-Attached X'):
            prepare_revolute_joint(plain, moving.id, fixed.id)
        base, moving, fixed, sibling = fixture()
        reversed_axis = prepare_joint_offset(base, fixed.id, (0, 0, 0), flip=True)
        with self.assertRaisesRegex(ValueError, 'axes must match'):
            prepare_revolute_joint(reversed_axis, moving.id, fixed.id)
        with self.assertRaisesRegex(ValueError, 'circular-edge centers'):
            prepare_revolute_joint(base, moving.id, sibling[1].id)
        offset = prepare_joint_offset(base, fixed.id, (0, 0, .1))
        with self.assertRaisesRegex(ValueError, 'zero origin offsets'):
            prepare_revolute_joint(offset, moving.id, fixed.id)
        driven, feature = with_hinge(base, moving, fixed, 30)
        with self.assertRaisesRegex(ValueError, 'Only one revolute'):
            prepare_revolute_joint(driven, moving.id, fixed.id)
        extra = replace(feature, parameters={**feature.parameters, 'target_offset': [0, 0, 3]})
        with self.assertRaisesRegex(ValueError, 'no lift or lateral offsets'):
            driven.replacing(extra)
        for angle in (None, True, float('nan'), 361.):
            with self.assertRaisesRegex(ValueError, 'drive angle'):
                drive_revolute_joint(driven, feature.id, angle)
        shifted_base, moving2, fixed2, _ = fixture()
        shifted_base.set_parameters({'shift': '0.25', 'lift': '0'})
        with self.assertRaisesRegex(ValueError, 'must already coincide'):
            prepare_revolute_joint(shifted_base, moving2.id, fixed2.id)
        driven.set_parameters({'shift': '0.25', 'lift': '0'})
        self.assertNotIn(feature.id, driven.results)
        self.assertIn('no snap or lift', driven.blocked[feature.id])
        driven.set_parameters({'shift': '0', 'lift': '0.125'})
        self.assertNotIn(feature.id, driven.results)
        self.assertIn('no snap or lift', driven.blocked[feature.id])


    def test_unrelated_rigid_sibling_works_in_both_orders(self):
        graph, moving, fixed, pair = fixture()
        fixed_pose, static = with_rigid(graph, pair)
        joined, hinge = with_hinge(fixed_pose, moving, fixed, -30.)
        assert_pose(self, fixed_pose, joined, moving, fixed, -30.)
        self.assertTrue(joined.latest_solid.solids()[4].is_same(fixed_pose.latest_solid.solids()[4]))
        alone, other_hinge = with_hinge(graph, moving, fixed, 15.)
        assembled, other_rigid = with_rigid(alone, pair)
        updated = drive_revolute_joint(assembled, other_hinge.id, -70.)
        assert_pose(self, graph, updated, moving, fixed, -70.)
        np.testing.assert_allclose(tuple(updated.latest_solid.solids()[4].center()),
                                   tuple(assembled.latest_solid.solids()[4].center()), atol=1.e-8)
        removed = updated.without_features(updated.deletion_order(other_hinge.id))
        self.assertEqual(removed.latest_solid_id, other_rigid.id)
        self.assertEqual([entry.id for entry in joined.deletion_order(static.id)], [static.id])

    def test_archives_require_v16_and_fully_replay_on_reopen(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            base, moving, fixed, hinge = archives(directory)
            for mode in ('live', 'undo', 'redo'):
                path = directory / f'{mode}-v16.fcad'
                with ZipFile(path) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 16)
                _, _, _, active, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
                graph = active if mode == 'live' else FeatureGraph.from_data(history[mode][-1])
                self.assertEqual(graph.latest_solid_id, hinge.id)
                assert_pose(self, base, graph, moving, fixed, -60.)
                with self.assertRaisesRegex(ValueError, 'Revolute Joint data version'):
                    load_snapshot(directory / f'{mode}-forced-v15.fcad')

    def test_default_loader_rejects_hinge_payload_that_attempts_linear_motion(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            archives(directory)
            broken = directory / 'invalid.fcad'
            with ZipFile(directory / 'live-v16.fcad') as archive, ZipFile(broken, 'w') as output:
                for name in archive.namelist():
                    data = archive.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        hinge = next(feature for feature in manifest['feature_graph']['features']
                                     if feature['kind'] == REVOLUTE_JOINT_KIND)
                        hinge['parameters']['target_offset'] = [0, 0, 5]
                        data = json.dumps(manifest)
                    output.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'no lift or lateral offsets'):
                load_snapshot(broken)

    def test_construct_hinge_then_real_timeline_drive_preview_cancel_undo_redo(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        graph, moving, fixed, _ = fixture()
        manager.install_parametric_graph(graph)

        def choose(dialog):
            self.assertTrue(dialog.revolute)
            self.assertEqual(dialog.offsets, [])
            self.assertIsNone(dialog.mode)
            dialog.moving.setCurrentIndex(dialog.moving.findData(moving.id))
            dialog.stationary.setCurrentIndex(dialog.stationary.findData(fixed.id))
            self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
            return QtWidgets.QDialog.Accepted

        with patch.object(RigidJointDialog, 'exec', new=choose):
            self.assertTrue(owner.create_revolute_joint())
        jointed = manager.parametric_graph
        hinge = jointed.features[-1]
        self.assertIs(jointed.latest_solid, graph.latest_solid)
        editor = owner.timeline_feature_editor(hinge, jointed)
        name = 'rigid_joint_adjustment_preview'

        def change(dialog):
            self.assertEqual(dialog.windowTitle(), 'Drive Revolute Joint')
            self.assertFalse(dialog.moving.isEnabled())
            self.assertFalse(dialog.stationary.isEnabled())
            dialog.angle.setValue(-65.)
            dialog.preview.setChecked(True)
            self.assertIn(name, scene.actors, dialog.message.text())
            self.assertFalse(scene.actors[name].GetPickable())
            assert_pose(self, graph, dialog.candidate, moving, fixed, -65.)
            self.assertIs(manager.parametric_graph, jointed)

        def cancel(dialog):
            change(dialog)
            return QtWidgets.QDialog.Rejected

        def apply(dialog):
            change(dialog)
            return QtWidgets.QDialog.Accepted

        with patch.object(RigidJointDialog, 'exec', new=cancel):
            self.assertFalse(editor())
        self.assertIs(manager.parametric_graph, jointed)
        self.assertNotIn(name, scene.actors)
        with patch.object(RigidJointDialog, 'exec', new=apply):
            self.assertTrue(editor())
        self.assertNotIn(name, scene.actors)
        assert_pose(self, graph, manager.parametric_graph, moving, fixed, -65.)
        self.assertTrue(manager.undo_solid())
        assert_pose(self, graph, manager.parametric_graph, moving, fixed, 0.)
        self.assertTrue(manager.redo_solid())
        assert_pose(self, graph, manager.parametric_graph, moving, fixed, -65.)
