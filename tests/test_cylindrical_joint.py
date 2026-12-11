"""Exact independent axial travel and twist about one shared native axis."""

from dataclasses import replace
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

from test_as_built_joint import build_fixture as earlier_fixture, jointed as earlier_jointed
from test_revolute_joint import with_rigid
from test_slider_joint import fixture, with_slider
from UI.main.content import LayoutManager
from UI.main.rigid_joint_dialog import RigidJointDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import CYLINDRICAL_JOINT_KIND
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import live_joint_frame, prepare_joint_offset
from UI.model.rigid_joint import (REVOLUTE_DRIVE_ANGLE, SLIDER_DRIVE_DISTANCE, drive_cylindrical_joint,
                                  prepare_cylindrical_joint, prepare_revolute_joint, prepare_slider_joint)
from UI.model.snapshot import load_snapshot, save_snapshot


def jointed(graph, moving, fixed, *, distance=0., angle=0.):
    source, args = prepare_cylindrical_joint(graph, moving.id, fixed.id, distance=distance, angle=angle)
    feature = Feature.create('Cylindrical Joint', CYLINDRICAL_JOINT_KIND, args, source)
    candidate = graph.inserting(len(graph.features), (feature,))
    if feature.id not in candidate.results:
        raise AssertionError(candidate.blocked[feature.id])
    return candidate, feature


def assert_pose(case, original, moved, moving, fixed, distance, degrees):
    source, pivot = (live_joint_frame(original, item.id) for item in (moving, fixed))
    result, fixed_after = (live_joint_frame(moved, item.id) for item in (moving, fixed))
    case.assertIsNotNone(result)
    case.assertIsNotNone(fixed_after)
    pivot_point, normal = np.asarray(tuple(pivot.origin)), np.asarray(tuple(pivot.z_dir))
    angle = math.radians(degrees)
    cosine, sine = math.cos(angle), math.sin(angle)
    shift = normal * distance

    def rotated(vector):
        return vector * cosine + np.cross(normal, vector) * sine + normal * np.dot(normal, vector) * (1. - cosine)

    np.testing.assert_allclose(tuple(result.origin), np.asarray(tuple(source.origin)) + shift, atol=1.e-8)
    np.testing.assert_allclose(tuple(result.x_dir), rotated(np.asarray(tuple(source.x_dir))), atol=1.e-8)
    np.testing.assert_allclose(tuple(result.y_dir), rotated(np.asarray(tuple(source.y_dir))), atol=1.e-8)
    np.testing.assert_allclose(tuple(result.z_dir), normal, atol=1.e-8)
    for attr in ('origin', 'x_dir', 'y_dir', 'z_dir'):
        np.testing.assert_allclose(tuple(getattr(fixed_after, attr)), tuple(getattr(pivot, attr)), atol=1.e-8)
    initial, final = original.latest_solid.solids(), moved.latest_solid.solids()
    for i in (1, 2):
        offset = np.asarray(tuple(initial[i].center())) - pivot_point
        np.testing.assert_allclose(tuple(final[i].center()), pivot_point + rotated(offset) + shift, atol=1.e-8)
        case.assertAlmostEqual(initial[i].volume, final[i].volume)


def archives(directory):
    original, moving, fixed, _ = fixture(tilt=(38, -22, 17), lift=9)
    active, feature = jointed(original, moving, fixed, distance=-8.25, angle=67.)
    previous, previous_moving, previous_fixed, _ = earlier_fixture()
    v20, _ = earlier_jointed(previous, previous_moving, previous_fixed)
    for state in ('live', 'undo', 'redo'):
        before = active if state == 'live' else original
        path = directory / f'{state}-v21.fcad'
        save_snapshot(path, before.latest_solid, [], [], feature_graph=before,
                      graph_history={'undo': [v20.to_data(), *([active.to_data()] if state == 'undo' else [])],
                                     'redo': [active.to_data()] if state == 'redo' else []})
        with ZipFile(path) as src, ZipFile(directory / f'{state}-forced-v20.fcad', 'w') as output:
            for name in src.namelist():
                value = src.read(name)
                if name == 'manifest.json':
                    value = json.dumps({**json.loads(value), 'version': 20})
                output.writestr(name, value)
    return original, moving, fixed, feature


class CylindricalJointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_tilted_native_circular_axes_preserve_signed_gap_roll_and_body_topology(self):
        base, moving, fixed, _ = fixture(tilt=(27, 19, -37), lift=6)
        f0, m0 = live_joint_frame(base, fixed.id), live_joint_frame(base, moving.id)
        self.assertAlmostEqual((m0.origin - f0.origin).dot(f0.z_dir), 6.)
        self.assertGreater((m0.x_dir - f0.x_dir).length, .2)
        current, joint = jointed(base, moving, fixed)
        self.assertIs(current.latest_solid, base.latest_solid)
        for distance, angle in [(14., 60.), (0., -100.), (-8., 0.), (-6., 199.), (0., 360.), (0., 0.)]:
            current = drive_cylindrical_joint(current, joint.id, distance, angle)
            assert_pose(self, base, current, moving, fixed, distance, angle)
            self.assertEqual(current.features[-1].parameters[REVOLUTE_DRIVE_ANGLE], angle)
            old, new = base.latest_solid.solids(), current.latest_solid.solids()
            self.assertTrue(all(old[i].is_same(new[i]) for i in (0, 3, 4)))
            self.assertTrue(all(old[i].wrapped.IsPartner(new[i].wrapped) for i in (1, 2)))
            self.assertEqual(current.body_names[current.latest_solid_id], base.body_names[base.latest_solid_id])
        self.assertIs(current.latest_solid, base.latest_solid)

    def test_rebuild_continues_axial_change_but_rejects_lateral_or_multiple_movable(self):
        base, moving, fixed, _ = fixture(tilt=(15, -30, 35))
        graph, joint = jointed(base, moving, fixed, distance=-4, angle=50.)
        graph.set_parameters({'shift': '0', 'lift': '12'})
        unjointed = graph.without_features(graph.deletion_order(joint.id))
        assert_pose(self, unjointed, graph, moving, fixed, -4, 50.)
        graph.set_parameters({'shift': '.5', 'lift': '12'})
        self.assertIn('no lateral snap', graph.blocked[joint.id])
        flipped = prepare_joint_offset(base, fixed.id, (0, 0, 0), flip=True)
        with self.assertRaisesRegex(ValueError, r'matching \+Z'):
            prepare_cylindrical_joint(flipped, moving.id, fixed.id)
        offset = prepare_joint_offset(base, moving.id, (0, 0, 1))
        with self.assertRaisesRegex(ValueError, 'zero origin offsets'):
            prepare_cylindrical_joint(offset, moving.id, fixed.id)
        # Use a real planar origin from the same graph, not a foreign ID.
        planar, mover, noncircle, _ = fixture(planar=True)
        with self.assertRaisesRegex(ValueError, 'two circular-edge'):
            prepare_cylindrical_joint(planar, mover.id, noncircle.id)
        with self.assertRaisesRegex(ValueError, 'Only one movable joint'):
            prepare_revolute_joint(graph, moving.id, fixed.id)
        with self.assertRaisesRegex(ValueError, 'Only one movable joint'):
            prepare_slider_joint(graph, moving.id, fixed.id)
        slider, _ = with_slider(base, moving, fixed)
        with self.assertRaisesRegex(ValueError, 'Only one movable joint'):
            prepare_cylindrical_joint(slider, moving.id, fixed.id)
        with self.assertRaisesRegex(ValueError, 'Only one movable joint'):
            slider.inserting(len(slider.features), (joint,))
        for distance, angle, reason in [(True, 0, 'Cylindrical travel'), (1.e8, 0, 'Cylindrical travel'),
                                         (0, None, 'drive angle'), (0, 361., 'drive angle')]:
            with self.assertRaisesRegex(ValueError, reason):
                drive_cylindrical_joint(graph, joint.id, distance, angle)

    def test_independent_rigid_peer_remains_exact_and_zero_is_not_a_rigid_snap(self):
        base, moving, fixed, sibling = fixture(tilt=(23, -13, 12))
        rigid, peer = with_rigid(base, sibling)
        native, joint = jointed(rigid, moving, fixed)
        self.assertIs(native.latest_solid, rigid.latest_solid)
        changed = drive_cylindrical_joint(native, joint.id, -7., -80.)
        self.assertTrue(changed.latest_solid.solids()[4].is_same(rigid.latest_solid.solids()[4]))
        assert_pose(self, rigid, changed, moving, fixed, -7., -80.)
        self.assertEqual([item.id for item in changed.deletion_order(peer.id)], [peer.id])
        separate, previous = jointed(base, moving, fixed, distance=11., angle=45.)
        composed, other = with_rigid(separate, sibling)
        updated = drive_cylindrical_joint(composed, previous.id, -11., 80.)
        np.testing.assert_allclose(tuple(composed.latest_solid.solids()[4].center()),
                                   tuple(updated.latest_solid.solids()[4].center()), atol=1.e-8)
        self.assertEqual(updated.latest_solid_id, other.id)
        assert_pose(self, base, updated, moving, fixed, -11., 80.)

    def test_v21_replays_live_undo_redo_and_default_loader_rejects_lateral_payload(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            original, moving, fixed, feature = archives(directory)
            for state in ('live', 'undo', 'redo'):
                file = directory / f'{state}-v21.fcad'
                with ZipFile(file) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 21)
                _, _, _, active, history = load_snapshot(file, include_feature_graph=True, include_graph_history=True)
                current = active if state == 'live' else FeatureGraph.from_data(history[state][-1])
                self.assertEqual(current.latest_solid_id, feature.id)
                assert_pose(self, original, current, moving, fixed, -8.25, 67.)
                with self.assertRaisesRegex(ValueError, 'Cylindrical Joint data version'):
                    load_snapshot(directory / f'{state}-forced-v20.fcad')
            bad = directory / 'invalid-v21.fcad'
            with ZipFile(directory / 'live-v21.fcad') as archive, ZipFile(bad, 'w') as output:
                for name in archive.namelist():
                    value = archive.read(name)
                    if name == 'manifest.json':
                        data = json.loads(value)
                        target = next(item for item in data['feature_graph']['features'] if item['id'] == feature.id)
                        target['parameters']['target_offset'] = [1, 0, 0]
                        value = json.dumps(data)
                    output.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'only supports axial travel and rotation'):
                load_snapshot(bad)

    def test_actual_two_control_create_timeline_preview_cancel_and_undo_redo(self):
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

        def create(dialog):
            self.assertTrue(dialog.cylindrical)
            self.assertIsNone(dialog.mode)
            self.assertEqual(dialog.offsets, [])
            self.assertEqual(dialog.limit_fields, {})
            self.assertEqual(dialog.travel.suffix(), ' in')
            self.assertTrue(dialog.angle.isEnabled())
            dialog.moving.setCurrentIndex(dialog.moving.findData(moving.id))
            dialog.stationary.setCurrentIndex(dialog.stationary.findData(fixed.id))
            self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
            return QtWidgets.QDialog.Accepted

        with patch.object(RigidJointDialog, 'exec', new=create):
            self.assertTrue(owner.create_cylindrical_joint())
        original = manager.parametric_graph
        joint = original.features[-1]
        self.assertIs(original.latest_solid, document.latest_solid)
        editor = owner.timeline_feature_editor(joint, original)
        actor_name = 'rigid_joint_adjustment_preview'

        def change(dialog, result):
            self.assertEqual(dialog.windowTitle(), 'Drive Cylindrical Joint')
            self.assertFalse(dialog.moving.isEnabled())
            self.assertFalse(dialog.stationary.isEnabled())
            dialog.travel.setValue(-.25)
            dialog.angle.setValue(-65.)
            dialog.preview.setChecked(True)
            self.assertIn(actor_name, plotter.actors, dialog.message.text())
            self.assertFalse(plotter.actors[actor_name].GetPickable())
            assert_pose(self, document, dialog.candidate, moving, fixed, -6.35, -65.)
            self.assertIs(manager.parametric_graph, original)
            return result

        with patch.object(RigidJointDialog, 'exec', new=lambda dialog: change(dialog, QtWidgets.QDialog.Rejected)):
            self.assertFalse(editor())
        self.assertIs(manager.parametric_graph, original)
        self.assertNotIn(actor_name, plotter.actors)
        with patch.object(RigidJointDialog, 'exec', new=lambda dialog: change(dialog, QtWidgets.QDialog.Accepted)):
            self.assertTrue(editor())
        self.assertNotIn(actor_name, plotter.actors)
        assert_pose(self, document, manager.parametric_graph, moving, fixed, -6.35, -65.)
        self.assertTrue(manager.undo_solid())
        assert_pose(self, document, manager.parametric_graph, moving, fixed, 0., 0.)
        self.assertTrue(manager.redo_solid())
        assert_pose(self, document, manager.parametric_graph, moving, fixed, -6.35, -65.)
        params = manager.parametric_graph.features[-1].parameters
        self.assertEqual(params[SLIDER_DRIVE_DISTANCE], -6.35)
        self.assertEqual(params[REVOLUTE_DRIVE_ANGLE], -65.)
