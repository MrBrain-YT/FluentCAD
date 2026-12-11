"""Exact fixed-center Ball Joint with three fixed-axis rotations."""

import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from test_planar_joint import fixture as planar_fixture, joined as planar_joined
from test_revolute_joint import fixture as native_fixture, with_rigid
from UI.main.content import LayoutManager
from UI.main.rigid_joint_dialog import RigidJointDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import BALL_JOINT_KIND
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import JOINT_PLANE_METHOD, live_joint_frame, prepare_joint_offset
from UI.model.rigid_joint import BALL_DRIVE_XYZ, drive_ball_joint, prepare_ball_joint, prepare_slider_joint
from UI.model.snapshot import load_snapshot, save_snapshot


def joined(graph, moving, fixed, angles=(0., 0., 0.)):
    source, args = prepare_ball_joint(graph, moving.id, fixed.id, angles=angles)
    feature = Feature.create('Ball Joint', BALL_JOINT_KIND, args, source)
    candidate = graph.inserting(len(graph.features), (feature,))
    if feature.id not in candidate.results:
        raise AssertionError(candidate.blocked[feature.id])
    return candidate, feature


def expect_pose(case, base, changed, moving, fixed, angles, *, same_brep=True):
    first, station = (live_joint_frame(base, item.id) for item in (moving, fixed))
    actual, stationary = (live_joint_frame(changed, item.id) for item in (moving, fixed))
    case.assertIsNotNone(actual)
    case.assertIsNotNone(stationary)
    initial = np.array(tuple(first.origin))

    def turn(vector):
        for label, degrees in zip(('x_dir', 'y_dir', 'z_dir'), angles, strict=True):
            axis = np.array(tuple(getattr(station, label)))
            c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
            vector = c * vector + s * np.cross(axis, vector) + (1 - c) * axis * np.dot(axis, vector)
        return vector

    np.testing.assert_allclose(tuple(actual.origin), initial, atol=1.e-8)
    np.testing.assert_allclose(tuple(stationary.origin), tuple(station.origin), atol=1.e-8)
    for name in ('x_dir', 'y_dir', 'z_dir'):
        np.testing.assert_allclose(tuple(getattr(actual, name)), turn(np.array(tuple(getattr(first, name)))), atol=1.e-8)
        np.testing.assert_allclose(tuple(getattr(stationary, name)), tuple(getattr(station, name)), atol=1.e-8)
    before, after = base.latest_solid.solids(), changed.latest_solid.solids()
    if same_brep:
        case.assertTrue(before[0].is_same(after[0]))
        case.assertTrue(all(before[i].wrapped.IsPartner(after[i].wrapped) for i in (1, 2)))
    for i in (1, 2):
        np.testing.assert_allclose(tuple(after[i].center()), initial + turn(np.array(tuple(before[i].center())) - initial),
                                   atol=1.e-8)
        case.assertAlmostEqual(after[i].volume, before[i].volume)


def archives(directory):
    raw, moving, fixed, _ = native_fixture(tilt=(18, -29, 53))
    active, feature = joined(raw, moving, fixed, (24., -40., 107.))
    older, old_moving, old_fixed, _, _ = planar_fixture()
    planar, _ = planar_joined(older, old_moving, old_fixed, xy=(2., -5.), angle=38.)
    datum = Feature.create('Draft plane', 'datum_plane',
                           {'method': JOINT_PLANE_METHOD, 'origin_id': moving.id}, feature.id)
    sketch = Feature.create('Draft sketch', 'planar_sketch', {'entities': []}, datum.id)
    expanded = active.inserting(len(active.features), (datum, sketch))
    for state in ('live', 'undo', 'redo', 'draft'):
        selected = active if state == 'live' else raw
        file = directory / f'{state}-v24.fcad'
        save_snapshot(file, selected.latest_solid, [], [], feature_graph=selected,
                      graph_history={'undo': [planar.to_data(), *([active.to_data()] if state == 'undo' else [])],
                                     'redo': [active.to_data()] if state == 'redo' else []},
                      sketch_draft={'graph': expanded.to_data(), 'sketch_id': sketch.id, 'is_new': True}
                      if state == 'draft' else None)
        with ZipFile(file) as archive, ZipFile(directory / f'{state}-forced-v23.fcad', 'w') as out:
            for name in archive.namelist():
                data = archive.read(name)
                if name == 'manifest.json':
                    data = json.dumps({**json.loads(data), 'version': 23})
                out.writestr(name, data)
    return raw, moving, fixed, feature


class BallJointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_tilted_exact_independent_axes_with_authored_misalignment(self):
        base, moving, fixed, _ = native_fixture(tilt=(28., -34., 59.))
        base = prepare_joint_offset(base, moving.id, (0., 0., 0.), angle=29., flip=True, body_attached=True)
        graph, joint = joined(base, moving, fixed)
        self.assertIs(base.latest_solid, graph.latest_solid)
        for angles in ((70., 0., 0.), (0., -55., 0.), (0., 0., 115.), (21., -83., 179.), (31., 90., -58.),
                       (360., -360., 360.), (0., 0., 0.)):
            with self.subTest(angles=angles):
                graph = drive_ball_joint(graph, joint.id, angles)
                expect_pose(self, base, graph, moving, fixed, angles)
                self.assertEqual(graph.features[-1].parameters[BALL_DRIVE_XYZ], list(angles))

    def test_movable_slot_input_and_rebuild_guard_with_independent_rigid(self):
        base, moving, fixed, sibling = native_fixture()
        before, rigid = with_rigid(base, sibling)
        graph, joint = joined(before, moving, fixed, (12., 41., -27.))
        changed = drive_ball_joint(graph, joint.id, (-29., 70., 101.))
        expect_pose(self, before, changed, moving, fixed, (-29., 70., 101.))
        self.assertTrue(before.latest_solid.solids()[4].is_same(changed.latest_solid.solids()[4]))
        self.assertEqual([item.id for item in changed.deletion_order(rigid.id)], [rigid.id])
        for angles in ((True, 2, 0), (1, 2), (1, 2, 3, 4), (float('inf'), 0, 0), (361, 1, 2)):
            with self.assertRaises(ValueError):
                drive_ball_joint(graph, joint.id, angles)
        with self.assertRaisesRegex(ValueError, 'Only one movable'):
            prepare_slider_joint(graph, moving.id, fixed.id)
        offset = prepare_joint_offset(base, moving.id, (0.001, 0, 0), body_attached=True)
        with self.assertRaisesRegex(ValueError, 'zero origin offsets'):
            prepare_ball_joint(offset, moving.id, fixed.id)
        datum = Feature.create('Driven plane', 'datum_plane',
                               {'method': JOINT_PLANE_METHOD, 'origin_id': moving.id}, joint.id)
        child = changed.inserting(len(changed.features), (datum,))
        after = drive_ball_joint(child, joint.id, (0, -63, 111))
        self.assertGreater((child.results[datum.id].z_dir - after.results[datum.id].z_dir).length, 0.5)
        np.testing.assert_allclose(tuple(after.results[datum.id].origin),
                                   tuple(child.results[datum.id].origin), atol=1.e-8)
        altered = FeatureGraph(after.features, {'shift': '2', 'lift': '0'}, previous=after)
        self.assertIn('must already coincide', altered.blocked[joint.id])
        self.assertNotIn(joint.id, altered.results)
        self.assertNotIn(datum.id, altered.results)

    def test_v24_only_ball_and_no_extra_persisted_coordinates(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            original, moving, fixed, feature = archives(directory)
            for mode in ('live', 'undo', 'redo', 'draft'):
                path = directory / f'{mode}-v24.fcad'
                with ZipFile(path) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 24)
                _, _, _, graph, history, draft = load_snapshot(
                    path, include_feature_graph=True, include_graph_history=True, include_sketch_draft=True)
                selected = (graph if mode == 'live' else draft[0] if mode == 'draft'
                            else FeatureGraph.from_data(history[mode][-1]))
                self.assertEqual(selected.latest_solid_id, feature.id)
                expect_pose(self, original, selected, moving, fixed, (24., -40., 107.), same_brep=False)
                with self.assertRaisesRegex(ValueError, 'Ball Joint data version'):
                    load_snapshot(directory / f'{mode}-forced-v23.fcad')
            bad = directory / 'malformed-v24.fcad'
            with ZipFile(directory / 'live-v24.fcad') as archive, ZipFile(bad, 'w') as dest:
                for entry in archive.namelist():
                    content = archive.read(entry)
                    if entry == 'manifest.json':
                        data = json.loads(content)
                        step = next(item for item in data['feature_graph']['features'] if item['id'] == feature.id)
                        step['parameters'][BALL_DRIVE_XYZ].append(4)
                        content = json.dumps(data)
                    dest.writestr(entry, content)
            with self.assertRaisesRegex(ValueError, 'exactly three'):
                load_snapshot(bad)

    def test_actual_numeric_three_controls_preview_cancel_and_undo_redo(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.report_status = Mock()
        owner.panel_inputs = Mock(active_dialog=None)
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = owner.action_manager = ActionManager(plotter)
        base, moving, fixed, _ = native_fixture(tilt=(17., -31., 28.))
        manager.install_parametric_graph(base)
        manager.document_units = 'in'

        def select(dialog):
            self.assertTrue(dialog.ball)
            self.assertIsNone(dialog.mode)
            self.assertIsNone(dialog.travel)
            self.assertEqual(len(dialog.offsets), 0)
            self.assertIsNone(dialog.angle)
            self.assertEqual(len(dialog.ball_angles), 3)
            self.assertEqual(dialog.ball_angles[0].suffix(), '°')
            dialog.moving.setCurrentIndex(dialog.moving.findData(moving.id))
            dialog.stationary.setCurrentIndex(dialog.stationary.findData(fixed.id))
            self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
            return QtWidgets.QDialog.Accepted

        with patch.object(RigidJointDialog, 'exec', new=select):
            self.assertTrue(owner.create_ball_joint())
        original = manager.parametric_graph
        feature = original.features[-1]
        self.assertIs(original.latest_solid, base.latest_solid)
        editor = owner.timeline_feature_editor(feature, original)
        actor = 'rigid_joint_adjustment_preview'

        def edit(dialog, outcome):
            self.assertEqual(dialog.windowTitle(), 'Drive Ball Joint')
            dialog.ball_angles[0].setValue(33)
            dialog.ball_angles[1].setValue(-54)
            dialog.ball_angles[2].setValue(99.)
            dialog.preview.setChecked(True)
            self.assertIn(actor, plotter.actors, dialog.message.text())
            self.assertFalse(plotter.actors[actor].GetPickable())
            self.assertIs(manager.parametric_graph, original)
            expect_pose(self, base, dialog.candidate, moving, fixed, (33., -54., 99.))
            return outcome

        with patch.object(RigidJointDialog, 'exec', new=lambda dialog: edit(dialog, QtWidgets.QDialog.Rejected)):
            self.assertFalse(editor())
        self.assertIs(manager.parametric_graph, original)
        self.assertNotIn(actor, plotter.actors)
        with patch.object(RigidJointDialog, 'exec', new=lambda dialog: edit(dialog, QtWidgets.QDialog.Accepted)):
            self.assertTrue(editor())
        self.assertNotIn(actor, plotter.actors)
        expect_pose(self, base, manager.parametric_graph, moving, fixed, (33., -54., 99.))
        self.assertTrue(manager.undo_solid())
        expect_pose(self, base, manager.parametric_graph, moving, fixed, (0., 0., 0.))
        self.assertTrue(manager.redo_solid())
        expect_pose(self, base, manager.parametric_graph, moving, fixed, (33., -54., 99.))
