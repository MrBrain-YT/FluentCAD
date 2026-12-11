"""Exact signed linear Slider state, no rotation or lateral travel."""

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

from test_revolute_joint import fixture as native_fixture, with_hinge, with_rigid
from test_tolerant_surface_stitch import make_feature as tolerant_stitch, model as tolerance_fixture
from UI.main.content import LayoutManager
from UI.main.rigid_joint_dialog import RigidJointDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import SLIDER_JOINT_KIND
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import (JOINT_FACE_CENTER, live_joint_frame, prepare_joint_face_center, prepare_joint_offset)
from UI.model.rigid_joint import SLIDER_DRIVE_DISTANCE, drive_slider_joint, prepare_revolute_joint, prepare_slider_joint
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture(*, tilt=(0, 0, 0), lift=3., planar=False):
    graph, mover, fixed, sibling = native_fixture(tilt=tilt)
    graph.set_parameters({'shift': '0', 'lift': str(lift)})
    # Verify that an authored nonmatching roll is preserved, not snapped.
    graph = prepare_joint_offset(graph, mover.id, (0, 0, 0), angle=29.)
    if planar:
        origin = live_joint_frame(graph, fixed.id)
        shape = graph.latest_solid
        body = shape.solids()[0]
        planar_end = min((face for face in body.faces() if face.is_planar),
                         key=lambda face: (face.center() - origin.origin).length)
        index = next(i for i, face in enumerate(shape.faces()) if face.is_same(planar_end))
        source, args = prepare_joint_face_center(graph, index)
        fixed = Feature.create('Fixed Native Planar Center', JOINT_FACE_CENTER, args, source)
        graph = graph.inserting(len(graph.features), (fixed,))
        graph = prepare_joint_offset(graph, fixed.id, (0, 0, 0), body_attached=True)
    return graph, mover, fixed, sibling


def with_slider(graph, moving, stationary, distance=0.):
    source, args = prepare_slider_joint(graph, moving.id, stationary.id, distance=distance)
    feature = Feature.create('Slider Joint', SLIDER_JOINT_KIND, args, source)
    updated = graph.inserting(len(graph.features), (feature,))
    if feature.id not in updated.results:
        raise AssertionError(updated.blocked[feature.id])
    return updated, feature


def assert_pose(case, initial, moved, moving, stationary, distance, *, same_topology=True):
    before = live_joint_frame(initial, moving.id)
    axis = live_joint_frame(initial, stationary.id)
    after = live_joint_frame(moved, moving.id)
    stationary_after = live_joint_frame(moved, stationary.id)
    case.assertIsNotNone(after)
    case.assertIsNotNone(stationary_after)
    travel = np.asarray(tuple(axis.z_dir)) * distance
    np.testing.assert_allclose(tuple(after.origin), np.asarray(tuple(before.origin)) + travel, atol=1.e-8)
    for coordinate in ('x_dir', 'y_dir', 'z_dir'):
        np.testing.assert_allclose(tuple(getattr(after, coordinate)), tuple(getattr(before, coordinate)), atol=1.e-8)
        np.testing.assert_allclose(tuple(getattr(stationary_after, coordinate)), tuple(getattr(axis, coordinate)), atol=1.e-8)
    np.testing.assert_allclose(tuple(stationary_after.origin), tuple(axis.origin), atol=1.e-8)
    before_bodies, after_bodies = initial.latest_solid.solids(), moved.latest_solid.solids()
    for i in (1, 2):
        np.testing.assert_allclose(tuple(after_bodies[i].center()), np.asarray(tuple(before_bodies[i].center())) + travel,
                                   atol=1.e-8)
        if same_topology:
            case.assertTrue(before_bodies[i].wrapped.IsPartner(after_bodies[i].wrapped))
        case.assertAlmostEqual(before_bodies[i].volume, after_bodies[i].volume)


def archives(directory):
    base, moving, fixed, _ = fixture(tilt=(17, -28, 43))
    slider, joint = with_slider(base, moving, fixed, -26.)
    older, surfaces = tolerance_fixture()
    opened = tolerant_stitch(older, *surfaces)
    v18 = older.inserting(len(older.features), (opened,))
    if opened.id not in v18.results:
        raise AssertionError(v18.blocked[opened.id])
    for state in ('live', 'undo', 'redo'):
        active = slider if state == 'live' else base
        archive_path = directory / f'{state}-v19.fcad'
        save_snapshot(archive_path, active.latest_solid, [], [], feature_graph=active,
                      graph_history={'undo': [v18.to_data(), *([slider.to_data()] if state == 'undo' else [])],
                                     'redo': [slider.to_data()] if state == 'redo' else []})
        with ZipFile(archive_path) as archive, ZipFile(directory / f'{state}-forced-v18.fcad', 'w') as downgrade:
            for name in archive.namelist():
                data = archive.read(name)
                if name == 'manifest.json':
                    data = json.dumps({**json.loads(data), 'version': 18})
                downgrade.writestr(name, data)
    return base, moving, fixed, joint


class SliderJointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_tilted_native_axis_signed_absolute_moves_preserve_gap_roll_and_shapes(self):
        for tilt, planar in [((0, 0, 0), False), ((32, -18, 45), True)]:
            base, moving, fixed, _ = fixture(tilt=tilt, planar=planar)
            first, second = live_joint_frame(base, moving.id), live_joint_frame(base, fixed.id)
            delta = first.origin - second.origin
            self.assertAlmostEqual(delta.dot(second.z_dir), 3.)
            self.assertGreater((first.x_dir - second.x_dir).length, .2)
            working, joint = with_slider(base, moving, fixed)
            self.assertIs(working.latest_solid, base.latest_solid)
            for drive in (4.5, -12., 0.):
                working = drive_slider_joint(working, joint.id, drive)
                assert_pose(self, base, working, moving, fixed, drive)
                self.assertEqual(working.features[-1].parameters[SLIDER_DRIVE_DISTANCE], drive)
                self.assertEqual(working.body_names[working.latest_solid_id], base.body_names[base.latest_solid_id])
                before, after = base.latest_solid.solids(), working.latest_solid.solids()
                self.assertTrue(all(after[i].is_same(before[i]) for i in (0, 3, 4)))

    def test_rebuild_axial_changes_but_rejects_lateral_tilt_limits_and_second_motion(self):
        base, moving, fixed, _ = fixture()
        solved, joint = with_slider(base, moving, fixed, 3.)
        self.assertEqual(solved.latest_solid_id, joint.id)
        solved.set_parameters({'shift': '0', 'lift': '8'})
        self.assertEqual(solved.latest_solid_id, joint.id)
        separation = live_joint_frame(solved, moving.id).origin - live_joint_frame(solved, fixed.id).origin
        self.assertAlmostEqual(separation.length, 11.)
        unjointed = solved.without_features(solved.deletion_order(joint.id))
        assert_pose(self, unjointed, solved, moving, fixed, 3.)
        solved.set_parameters({'shift': '.25', 'lift': '8'})
        self.assertIn('no lateral snap', solved.blocked[joint.id])
        flipped = prepare_joint_offset(base, fixed.id, (0, 0, 0), flip=True)
        with self.assertRaisesRegex(ValueError, r'matching \+Z'):
            prepare_slider_joint(flipped, moving.id, fixed.id)
        offset = prepare_joint_offset(base, fixed.id, (0, 0, 1.))
        with self.assertRaisesRegex(ValueError, 'zero origin offsets'):
            prepare_slider_joint(offset, moving.id, fixed.id)
        with self.assertRaisesRegex(ValueError, 'Only one movable joint'):
            prepare_revolute_joint(solved, moving.id, fixed.id)
        with self.assertRaisesRegex(ValueError, 'Only one slider'):
            prepare_slider_joint(solved, moving.id, fixed.id)
        coaxial, hinge_moving, hinge_fixed, _ = fixture(lift=0.)
        _, forbidden = with_slider(coaxial, hinge_moving, hinge_fixed)
        earlier_hinge, _ = with_hinge(coaxial, hinge_moving, hinge_fixed)
        with self.assertRaisesRegex(ValueError, 'Only one movable joint'):
            prepare_slider_joint(earlier_hinge, hinge_moving.id, hinge_fixed.id)
        with self.assertRaisesRegex(ValueError, 'Only one movable joint'):
            earlier_hinge.inserting(len(earlier_hinge.features), (forbidden,))

        for distance in (None, False, float('nan'), float('inf'), 1e7):
            with self.assertRaisesRegex(ValueError, 'Slider travel'):
                drive_slider_joint(solved, joint.id, distance)
        injected = replace(joint, parameters={**joint.parameters, 'drive_angle': 23.})
        valid, existing = with_slider(base, moving, fixed)
        with self.assertRaisesRegex(ValueError, 'no rotation or lateral offset'):
            valid.replacing(replace(injected, id=existing.id))

    def test_other_independent_rigid_siblings_stay_exact(self):
        base, moving, fixed, pair = fixture(tilt=(0, 32, 28))
        rigid, partner = with_rigid(base, pair)
        assembled, slider = with_slider(rigid, moving, fixed, -5.)
        assert_pose(self, rigid, assembled, moving, fixed, -5.)
        self.assertTrue(assembled.latest_solid.solids()[4].is_same(rigid.latest_solid.solids()[4]))
        alone, first = with_slider(base, moving, fixed, 6.)
        both, sibling = with_rigid(alone, pair)
        updated = drive_slider_joint(both, first.id, -7.)
        assert_pose(self, base, updated, moving, fixed, -7.)
        np.testing.assert_allclose(tuple(updated.latest_solid.solids()[4].center()),
                                   tuple(both.latest_solid.solids()[4].center()), atol=1.e-8)
        self.assertEqual(assembled.deletion_order(partner.id), [partner])
        self.assertEqual(assembled.latest_solid_id, slider.id)
        self.assertEqual(updated.latest_solid_id, sibling.id)

    def test_reopen_live_undo_redo_and_invalid_persisted_offsets(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            base, moving, fixed, joint = archives(directory)
            for state in ('live', 'undo', 'redo'):
                archive_path = directory / f'{state}-v19.fcad'
                with ZipFile(archive_path) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 19)
                _, _, _, active, history = load_snapshot(archive_path, include_feature_graph=True, include_graph_history=True)
                graph = active if state == 'live' else FeatureGraph.from_data(history[state][-1])
                restored_before = graph.without_features(graph.deletion_order(joint.id))
                assert_pose(self, restored_before, graph, moving, fixed, -26.)
                assert_pose(self, base, graph, moving, fixed, -26., same_topology=False)
                self.assertEqual(graph.latest_solid_id, joint.id)
                with self.assertRaisesRegex(ValueError, 'Slider Joint data version'):
                    load_snapshot(directory / f'{state}-forced-v18.fcad')
            corrupt = directory / 'lateral-v19.fcad'
            with ZipFile(directory / 'live-v19.fcad') as archive, ZipFile(corrupt, 'w') as output:
                for name in archive.namelist():
                    data = archive.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        target = next(item for item in manifest['feature_graph']['features'] if item['id'] == joint.id)
                        target['parameters']['target_offset'] = [1, 0, 0]
                        data = json.dumps(manifest)
                    output.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'no rotation or lateral offset'):
                load_snapshot(corrupt)

    def test_ui_only_axial_distance_with_native_preview_and_real_undo_redo(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.report_status = Mock()
        owner.panel_inputs = Mock(active_dialog=None)
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = owner.action_manager = ActionManager(plotter)
        document, moving, fixed, _ = fixture()
        manager.install_parametric_graph(document)
        manager.document_units = 'in'

        def author(dialog):
            self.assertTrue(dialog.slider)
            self.assertIsNone(dialog.angle)
            self.assertIsNone(dialog.mode)
            self.assertEqual(dialog.offsets, [])
            self.assertFalse(dialog.rest_button.isEnabled())
            self.assertTrue(all(not enabled.isChecked() for enabled, _, _ in dialog.limit_fields.values()))
            self.assertEqual(dialog.travel.suffix(), ' in')
            dialog.moving.setCurrentIndex(dialog.moving.findData(moving.id))
            dialog.stationary.setCurrentIndex(dialog.stationary.findData(fixed.id))
            self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
            return QtWidgets.QDialog.Accepted

        with patch.object(RigidJointDialog, 'exec', new=author):
            self.assertTrue(owner.create_slider_joint())
        before = manager.parametric_graph
        feature = before.features[-1]
        edit = owner.timeline_feature_editor(feature, before)
        name = 'rigid_joint_adjustment_preview'

        def drive(dialog, result):
            self.assertEqual(dialog.windowTitle(), 'Drive Slider Joint')
            self.assertFalse(dialog.moving.isEnabled())
            self.assertFalse(dialog.stationary.isEnabled())
            dialog.travel.setValue(-.25)
            dialog.preview.setChecked(True)
            self.assertIn(name, plotter.actors, dialog.message.text())
            self.assertFalse(plotter.actors[name].GetPickable())
            assert_pose(self, document, dialog.candidate, moving, fixed, -6.35)
            self.assertIs(manager.parametric_graph, before)
            return result

        with patch.object(RigidJointDialog, 'exec', new=lambda dialog: drive(dialog, QtWidgets.QDialog.Rejected)):
            self.assertFalse(edit())
        self.assertNotIn(name, plotter.actors)
        self.assertIs(manager.parametric_graph, before)
        with patch.object(RigidJointDialog, 'exec', new=lambda dialog: drive(dialog, QtWidgets.QDialog.Accepted)):
            self.assertTrue(edit())
        self.assertNotIn(name, plotter.actors)
        self.assertTrue(manager.undo_solid())
        assert_pose(self, document, manager.parametric_graph, moving, fixed, 0.)
        self.assertTrue(manager.redo_solid())
        assert_pose(self, document, manager.parametric_graph, moving, fixed, -6.35)
