"""A native orthogonal Pin-Slot: travel on slot X; twist about the moving pin Z."""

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

from test_cylindrical_joint import fixture as older_fixture, jointed as older_joint
from test_revolute_joint import fixture as native_fixture, with_rigid
from UI.main.content import LayoutManager
from UI.main.rigid_joint_dialog import RigidJointDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import PIN_SLOT_JOINT_KIND
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import JOINT_FACE_CENTER, live_joint_frame, prepare_joint_face_center, prepare_joint_offset
from UI.model.rigid_joint import (REVOLUTE_DRIVE_ANGLE, SLIDER_DRIVE_DISTANCE, drive_pin_slot_joint,
                                  prepare_pin_slot_joint, prepare_slider_joint)
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture(*, tilt=(0, 0, 0), start=5.):
    base, moving, old_fixed, sibling = native_fixture(tilt=tilt)
    base.set_parameters({'shift': str(start), 'lift': '0'})
    old_frame = live_joint_frame(base, old_fixed.id)
    body = base.latest_solid.solids()[0]
    face = min((item for item in body.faces() if item.is_planar),
               key=lambda item: (item.center() - old_frame.origin).length)
    index = next(i for i, item in enumerate(base.latest_solid.faces()) if item.is_same(face))
    source, args = prepare_joint_face_center(base, index)
    stationary = Feature.create('Declared Slot Frame', JOINT_FACE_CENTER, args, source)
    base = base.inserting(len(base.features), (stationary,))
    base = prepare_joint_offset(base, stationary.id, (0, 0, 0), body_attached=True)
    slot = live_joint_frame(base, stationary.id)
    target = (live_joint_frame(base, moving.id).origin - slot.origin).normalized()
    if start < 0.:
        target = -target
    # The real Edit Frame control writes this signed orientation about normal,
    # which declares the intended physical slot's line in the native face plane.
    angle = math.degrees(math.atan2(target.dot(slot.y_dir), target.dot(slot.x_dir)))
    base = prepare_joint_offset(base, stationary.id, (0, 0, 0), angle=angle)
    return base, moving, stationary, sibling


def joined(graph, moving, fixed, *, distance=0., angle=0.):
    source, args = prepare_pin_slot_joint(graph, moving.id, fixed.id, distance=distance, angle=angle)
    feature = Feature.create('Pin-Slot Joint', PIN_SLOT_JOINT_KIND, args, source)
    candidate = graph.inserting(len(graph.features), (feature,))
    if feature.id not in candidate.results:
        raise AssertionError(candidate.blocked[feature.id])
    return candidate, feature


def expect_pose(case, base, changed, moving, stationary, distance, degrees):
    pin, slot = (live_joint_frame(base, item.id) for item in (moving, stationary))
    moved, fixed = (live_joint_frame(changed, item.id) for item in (moving, stationary))
    case.assertIsNotNone(moved)
    case.assertIsNotNone(fixed)
    pin_point = np.asarray(tuple(pin.origin))
    pin_axis = np.asarray(tuple(pin.z_dir))
    travel_direction = np.asarray(tuple(slot.x_dir))
    angle = math.radians(degrees)
    cosine, sine = math.cos(angle), math.sin(angle)
    case.assertAlmostEqual(float(np.dot(pin_axis, travel_direction)), 0., places=10)

    def turn(raw):
        return (raw * cosine + np.cross(pin_axis, raw) * sine
                + pin_axis * np.dot(pin_axis, raw) * (1. - cosine))

    travel = travel_direction * distance
    np.testing.assert_allclose(tuple(moved.origin), pin_point + travel, atol=1.e-8)
    for axis in ('x_dir', 'y_dir', 'z_dir'):
        np.testing.assert_allclose(tuple(getattr(moved, axis)), turn(np.asarray(tuple(getattr(pin, axis)))), atol=1.e-8)
        np.testing.assert_allclose(tuple(getattr(fixed, axis)), tuple(getattr(slot, axis)), atol=1.e-8)
    np.testing.assert_allclose(tuple(fixed.origin), tuple(slot.origin), atol=1.e-8)
    before, after = base.latest_solid.solids(), changed.latest_solid.solids()
    for i in (1, 2):
        # The eccentric payload's center verifies the pivot is the pin,
        # which is offset from the stationary slot center in these fixtures.
        target = pin_point + turn(np.asarray(tuple(before[i].center())) - pin_point) + travel
        np.testing.assert_allclose(tuple(after[i].center()), target, atol=1.e-8)
        case.assertAlmostEqual(before[i].volume, after[i].volume)


def archives(directory):
    raw, moving, fixed, _ = fixture(tilt=(17, 34, -19))
    current, joint = joined(raw, moving, fixed, distance=-3.75, angle=81.)
    previous, older_moving, older_fixed, _ = older_fixture()
    v21, _ = older_joint(previous, older_moving, older_fixed, distance=5, angle=-70)
    for state in ('live', 'undo', 'redo'):
        selected = current if state == 'live' else raw
        file = directory / f'{state}-v22.fcad'
        save_snapshot(file, selected.latest_solid, [], [], feature_graph=selected,
                      graph_history={'undo': [v21.to_data(), *([current.to_data()] if state == 'undo' else [])],
                                     'redo': [current.to_data()] if state == 'redo' else []})
        with ZipFile(file) as archive, ZipFile(directory / f'{state}-forced-v21.fcad', 'w') as downgrade:
            for name in archive.namelist():
                data = archive.read(name)
                if name == 'manifest.json':
                    data = json.dumps({**json.loads(data), 'version': 21})
                downgrade.writestr(name, data)
    return raw, moving, fixed, joint


class PinSlotJointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_distinct_axes_tilted_and_rotation_uses_moving_pivot_not_slot_center(self):
        for tilt, along in [((0, 0, 0), 5.), ((24, -32, 47), -8.)]:
            base, moving, fixed, _ = fixture(tilt=tilt, start=along)
            pin, slot = (live_joint_frame(base, item.id) for item in (moving, fixed))
            self.assertAlmostEqual((pin.origin - slot.origin).dot(slot.x_dir), along)
            changed, joint = joined(base, moving, fixed)
            self.assertIs(changed.latest_solid, base.latest_solid)
            for distance, angle in ((0., 90.), (8., 0.), (-9., -40.), (3., 225.), (0., 360.), (0., 0.)):
                changed = drive_pin_slot_joint(changed, joint.id, distance, angle)
                expect_pose(self, base, changed, moving, fixed, distance, angle)
                old, new = base.latest_solid.solids(), changed.latest_solid.solids()
                self.assertTrue(all(old[i].is_same(new[i]) for i in (0, 3, 4)))
                self.assertTrue(all(old[i].wrapped.IsPartner(new[i].wrapped) for i in (1, 2)))
                self.assertEqual(changed.features[-1].parameters[SLIDER_DRIVE_DISTANCE], distance)
                self.assertEqual(changed.features[-1].parameters[REVOLUTE_DRIVE_ANGLE], angle)
            self.assertIs(changed.latest_solid, base.latest_solid)

    def test_rebuild_axes_and_reject_bad_line_wrong_role_and_other_movable(self):
        base, moving, fixed, pair = fixture()
        result, joint = joined(base, moving, fixed, distance=3., angle=55.)
        result.set_parameters({'shift': '9', 'lift': '0'})
        raw = result.without_features(result.deletion_order(joint.id))
        expect_pose(self, raw, result, moving, fixed, 3., 55.)
        result.set_parameters({'shift': '9', 'lift': '.5'})
        self.assertNotIn(joint.id, result.results)
        self.assertIn('in the slot plane', result.blocked[joint.id])
        wrong_slot = prepare_joint_offset(base, fixed.id, (0, 0, 0), angle=20.)
        with self.assertRaisesRegex(ValueError, 'stationary X slot line'):
            prepare_pin_slot_joint(wrong_slot, moving.id, fixed.id)
        reversed_axis = prepare_joint_offset(base, fixed.id, (0, 0, 0), flip=True)
        with self.assertRaisesRegex(ValueError, r'pin \+Z must match'):
            prepare_pin_slot_joint(reversed_axis, moving.id, fixed.id)
        with self.assertRaisesRegex(ValueError, 'moving circular center'):
            prepare_pin_slot_joint(base, pair[0].id, fixed.id)
        with self.assertRaisesRegex(ValueError, 'stationary planar center'):
            prepare_pin_slot_joint(base, moving.id, pair[1].id)
        with self.assertRaisesRegex(ValueError, 'Only one movable joint'):
            prepare_slider_joint(result, moving.id, fixed.id)
        for distance, angle, reason in [(False, 0, 'Pin-Slot travel'), (0, 361, 'drive angle'),
                                         (float('inf'), 0., 'Pin-Slot travel')]:
            with self.assertRaisesRegex(ValueError, reason):
                drive_pin_slot_joint(result, joint.id, distance, angle)

    def test_independent_rigid_sibling_remains_exact(self):
        base, moving, fixed, pair = fixture(tilt=(29, 14, -12))
        before, rigid = with_rigid(base, pair)
        both, motion = joined(before, moving, fixed, distance=6, angle=-40)
        expect_pose(self, before, both, moving, fixed, 6, -40)
        self.assertTrue(both.latest_solid.solids()[4].is_same(before.latest_solid.solids()[4]))
        changed = drive_pin_slot_joint(both, motion.id, -13., 19.)
        self.assertTrue(changed.latest_solid.solids()[4].is_same(before.latest_solid.solids()[4]))
        expect_pose(self, before, changed, moving, fixed, -13., 19.)
        self.assertEqual([item.id for item in both.deletion_order(rigid.id)], [rigid.id])

    def test_v22_live_undo_redo_and_no_arbitrary_persisted_coordinates(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            raw, moving, fixed, joint = archives(directory)
            for state in ('live', 'undo', 'redo'):
                file = directory / f'{state}-v22.fcad'
                with ZipFile(file) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 22)
                _, _, _, selected, history = load_snapshot(file, include_feature_graph=True, include_graph_history=True)
                graph = selected if state == 'live' else FeatureGraph.from_data(history[state][-1])
                expect_pose(self, raw, graph, moving, fixed, -3.75, 81.)
                self.assertEqual(graph.latest_solid_id, joint.id)
                with self.assertRaisesRegex(ValueError, 'Pin-Slot Joint data version'):
                    load_snapshot(directory / f'{state}-forced-v21.fcad')
            bad_file = directory / 'extraneous-coordinate.fcad'
            with ZipFile(directory / 'live-v22.fcad') as archive, ZipFile(bad_file, 'w') as output:
                for name in archive.namelist():
                    data = archive.read(name)
                    if name == 'manifest.json':
                        manifest = json.loads(data)
                        step = next(item for item in manifest['feature_graph']['features'] if item['id'] == joint.id)
                        step['parameters']['target_offset'] = [0, 2, 0]
                        data = json.dumps(manifest)
                    output.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'only supports slot travel and rotation'):
                load_snapshot(bad_file)

    def test_actual_native_two_controls_and_cancel_preview_undo_redo(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.report_status = Mock()
        owner.panel_inputs = Mock(active_dialog=None)
        plotter = pv.Plotter(off_screen=True)
        self.addCleanup(plotter.close)
        manager = owner.action_manager = ActionManager(plotter)
        base, moving, slot, _ = fixture()
        manager.install_parametric_graph(base)
        manager.document_units = 'in'

        def create(dialog):
            self.assertTrue(dialog.pin_slot)
            self.assertIsNone(dialog.mode)
            self.assertEqual(dialog.offsets, [])
            self.assertEqual(dialog.limit_fields, {})
            self.assertEqual(dialog.travel.suffix(), ' in')
            self.assertEqual(dialog.moving.findData(slot.id), -1)
            self.assertEqual(dialog.stationary.findData(moving.id), -1)
            dialog.moving.setCurrentIndex(dialog.moving.findData(moving.id))
            dialog.stationary.setCurrentIndex(dialog.stationary.findData(slot.id))
            self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
            return QtWidgets.QDialog.Accepted

        with patch.object(RigidJointDialog, 'exec', new=create):
            self.assertTrue(owner.create_pin_slot_joint())
        before = manager.parametric_graph
        feature = before.features[-1]
        self.assertIs(before.latest_solid, base.latest_solid)
        action = owner.timeline_feature_editor(feature, before)
        actor = 'rigid_joint_adjustment_preview'

        def edit(dialog, result):
            self.assertEqual(dialog.windowTitle(), 'Drive Pin-Slot Joint')
            dialog.travel.setValue(-.25)
            dialog.angle.setValue(65.)
            dialog.preview.setChecked(True)
            self.assertIn(actor, plotter.actors, dialog.message.text())
            self.assertFalse(plotter.actors[actor].GetPickable())
            expect_pose(self, base, dialog.candidate, moving, slot, -6.35, 65.)
            self.assertIs(manager.parametric_graph, before)
            return result

        with patch.object(RigidJointDialog, 'exec', new=lambda dialog: edit(dialog, QtWidgets.QDialog.Rejected)):
            self.assertFalse(action())
        self.assertIs(manager.parametric_graph, before)
        self.assertNotIn(actor, plotter.actors)
        with patch.object(RigidJointDialog, 'exec', new=lambda dialog: edit(dialog, QtWidgets.QDialog.Accepted)):
            self.assertTrue(action())
        self.assertNotIn(actor, plotter.actors)
        expect_pose(self, base, manager.parametric_graph, moving, slot, -6.35, 65.)
        self.assertTrue(manager.undo_solid())
        expect_pose(self, base, manager.parametric_graph, moving, slot, 0., 0.)
        self.assertTrue(manager.redo_solid())
        expect_pose(self, base, manager.parametric_graph, moving, slot, -6.35, 65.)
