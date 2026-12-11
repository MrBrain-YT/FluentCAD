"""Two tangent coordinates and a native face-normal twist for Planar Joint."""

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

from test_pin_slot_joint import fixture as pin_fixture, joined as pin_joined
from test_revolute_joint import fixture as native_fixture, with_rigid
from UI.main.content import LayoutManager
from UI.main.rigid_joint_dialog import RigidJointDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import PLANAR_JOINT_KIND
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import JOINT_FACE_CENTER, JOINT_PLANE_METHOD, live_joint_frame, prepare_joint_face_center, prepare_joint_offset
from UI.model.rigid_joint import PLANAR_DRIVE_XY, REVOLUTE_DRIVE_ANGLE, drive_planar_joint, prepare_planar_joint, prepare_slider_joint
from UI.model.snapshot import load_snapshot, save_snapshot


def fixture(*, tilt=(0, 0, 0)):
    graph, circular, native_fixed, sibling = native_fixture(tilt=tilt)
    moving_solid = graph.features[1]
    position = list(moving_solid.parameters['position'])
    position[1] = 7.
    graph = graph.replacing(replace(moving_solid, parameters={**moving_solid.parameters, 'position': position}))
    graph.set_parameters({'shift': '14', 'lift': '-4'})
    shape = graph.latest_solid
    axis = live_joint_frame(graph, native_fixed.id).z_dir

    def center(i, name):
        body = shape.solids()[i]
        face = max((face for face in body.faces() if face.is_planar), key=lambda face: face.normal_at().dot(axis))
        index = next(j for j, candidate in enumerate(shape.faces()) if candidate.is_same(face))
        source, args = prepare_joint_face_center(graph, index)
        return Feature.create(name, JOINT_FACE_CENTER, args, source)

    moving, fixed = center(1, 'Moving native plane'), center(0, 'Stationary native plane')
    graph = graph.inserting(len(graph.features), (moving, fixed))
    graph = prepare_joint_offset(graph, moving.id, (0, 0, 0), angle=35., body_attached=True)
    graph = prepare_joint_offset(graph, fixed.id, (0, 0, 0), angle=-29., body_attached=True)
    return graph, moving, fixed, sibling, circular


def joined(graph, moving, fixed, *, xy=(0., 0.), angle=0.):
    source, args = prepare_planar_joint(graph, moving.id, fixed.id, xy=xy, angle=angle)
    feature = Feature.create('Planar Joint', PLANAR_JOINT_KIND, args, source)
    candidate = graph.inserting(len(graph.features), (feature,))
    if feature.id not in candidate.results:
        raise AssertionError(candidate.blocked[feature.id])
    return candidate, feature


def expect_pose(case, base, changed, moving, fixed, xy, degrees):
    src, station = (live_joint_frame(base, item.id) for item in (moving, fixed))
    actual, fixed_after = (live_joint_frame(changed, item.id) for item in (moving, fixed))
    case.assertIsNotNone(actual)
    case.assertIsNotNone(fixed_after)
    normal = np.asarray(tuple(station.z_dir))
    initial = np.asarray(tuple(src.origin))
    shift = np.asarray(tuple(station.x_dir)) * xy[0] + np.asarray(tuple(station.y_dir)) * xy[1]
    theta = math.radians(degrees)
    c, s = math.cos(theta), math.sin(theta)

    def turn(vector):
        return vector * c + np.cross(normal, vector) * s + normal * np.dot(normal, vector) * (1. - c)

    np.testing.assert_allclose(tuple(actual.origin), initial + shift, atol=1.e-8)
    for field in ('x_dir', 'y_dir', 'z_dir'):
        np.testing.assert_allclose(tuple(getattr(actual, field)), turn(np.asarray(tuple(getattr(src, field)))), atol=1.e-8)
        np.testing.assert_allclose(tuple(getattr(fixed_after, field)), tuple(getattr(station, field)), atol=1.e-8)
    np.testing.assert_allclose(tuple(fixed_after.origin), tuple(station.origin), atol=1.e-8)
    case.assertAlmostEqual(float(np.dot(np.asarray(tuple(actual.origin - fixed_after.origin)), normal)), 0., places=8)
    before, after = base.latest_solid.solids(), changed.latest_solid.solids()
    for i in (1, 2):
        np.testing.assert_allclose(tuple(after[i].center()), initial + turn(np.asarray(tuple(before[i].center())) - initial) + shift,
                                   atol=1.e-8)
        case.assertAlmostEqual(before[i].volume, after[i].volume)


def archives(directory):
    raw, moving, fixed, _, _ = fixture(tilt=(18, -29, 53))
    active, feature = joined(raw, moving, fixed, xy=(2., -6.), angle=88.)
    older, old_moving, old_fixed, _ = pin_fixture()
    pin_slot, _ = pin_joined(older, old_moving, old_fixed, distance=2., angle=-40.)
    for state in ('live', 'undo', 'redo'):
        selected = active if state == 'live' else raw
        file = directory / f'{state}-v23.fcad'
        save_snapshot(file, selected.latest_solid, [], [], feature_graph=selected,
                      graph_history={'undo': [pin_slot.to_data(), *([active.to_data()] if state == 'undo' else [])],
                                     'redo': [active.to_data()] if state == 'redo' else []})
        with ZipFile(file) as archive, ZipFile(directory / f'{state}-forced-v22.fcad', 'w') as out:
            for name in archive.namelist():
                data = archive.read(name)
                if name == 'manifest.json':
                    data = json.dumps({**json.loads(data), 'version': 22})
                out.writestr(name, data)
    return raw, moving, fixed, feature


class PlanarJointTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_signed_independent_coordinates_and_twist_keep_modeled_tilt_roll_and_tshapes(self):
        for tilt in ((0, 0, 0), (24, -37, 46)):
            base, moving, fixed, _, _ = fixture(tilt=tilt)
            a, b = (live_joint_frame(base, item.id) for item in (moving, fixed))
            self.assertGreater((a.origin - b.origin).length, 10)
            self.assertGreater((a.x_dir - b.x_dir).length, .5)
            graph, feature = joined(base, moving, fixed)
            self.assertIs(graph.latest_solid, base.latest_solid)
            for xy, angle in [((4., 0.), 0.), ((0., -11.), 0.), ((0., 0.), 85.),
                              ((-9., 3.), -63.), ((6., -5.), 221.), ((0., 0.), 360.), ((0., 0.), 0.)]:
                graph = drive_planar_joint(graph, feature.id, xy, angle)
                expect_pose(self, base, graph, moving, fixed, xy, angle)
                before, after = base.latest_solid.solids(), graph.latest_solid.solids()
                self.assertTrue(all(after[i].is_same(before[i]) for i in (0, 3, 4)))
                self.assertTrue(all(after[i].wrapped.IsPartner(before[i].wrapped) for i in (1, 2)))
                self.assertEqual(graph.features[-1].parameters[PLANAR_DRIVE_XY], list(xy))
                self.assertEqual(graph.features[-1].parameters[REVOLUTE_DRIVE_ANGLE], angle)
            self.assertIs(graph.latest_solid, base.latest_solid)

    def test_upstream_motion_stays_associative_in_plane_and_stale_gap_invalidates(self):
        base, moving, fixed, _, circular = fixture(tilt=(11, 23, -19))
        graph, feature = joined(base, moving, fixed, xy=(7, -3), angle=-84)
        datum = Feature.create('Driven plane', 'datum_plane',
                               {'method': JOINT_PLANE_METHOD, 'origin_id': moving.id}, feature.id)
        child = graph.inserting(len(graph.features), (datum,))
        child.set_parameters({'shift': '16', 'lift': '-4'})
        manual = child.without_features(child.deletion_order(feature.id))
        expect_pose(self, manual, child, moving, fixed, (7, -3), -84)
        np.testing.assert_allclose(tuple(child.results[datum.id].origin), tuple(live_joint_frame(child, moving.id).origin))
        child.set_parameters({'shift': '16', 'lift': '-3.5'})
        self.assertIn('no out-of-plane snap', child.blocked[feature.id])
        self.assertNotIn(datum.id, child.results)
        flipped = prepare_joint_offset(base, fixed.id, (0, 0, 0), flip=True)
        with self.assertRaisesRegex(ValueError, r'same \+Z direction'):
            prepare_planar_joint(flipped, moving.id, fixed.id)
        height = prepare_joint_offset(base, fixed.id, (0, 0, .5))
        with self.assertRaisesRegex(ValueError, 'zero origin offsets'):
            prepare_planar_joint(height, moving.id, fixed.id)
        with self.assertRaisesRegex(ValueError, 'two planar face centers'):
            prepare_planar_joint(base, circular.id, fixed.id)
        with self.assertRaisesRegex(ValueError, 'Only one movable joint'):
            prepare_slider_joint(graph, moving.id, fixed.id)
        for xy, angle, message in [([2, 3, 4], 0, 'exactly two'), ([True, 5], 0, 'Planar travel'),
                                    ([0, float('inf')], 0, 'Planar travel'), ([0, 0], -361., 'drive angle')]:
            with self.assertRaisesRegex(ValueError, message):
                drive_planar_joint(graph, feature.id, xy, angle)

    def test_scope_preserves_independent_rigid_sibling(self):
        base, moving, fixed, peer, _ = fixture()
        before, rigid = with_rigid(base, peer)
        combined, planar = joined(before, moving, fixed, xy=(5., 2.), angle=-50.)
        self.assertTrue(before.latest_solid.solids()[4].is_same(combined.latest_solid.solids()[4]))
        modified = drive_planar_joint(combined, planar.id, (-4, 8), 24.)
        self.assertTrue(before.latest_solid.solids()[4].is_same(modified.latest_solid.solids()[4]))
        expect_pose(self, before, modified, moving, fixed, (-4, 8), 24.)
        self.assertEqual([item.id for item in modified.deletion_order(rigid.id)], [rigid.id])

    def test_v23_only_planar_and_no_extra_persisted_coordinates(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            original, moving, fixed, feature = archives(directory)
            for mode in ('live', 'undo', 'redo'):
                path = directory / f'{mode}-v23.fcad'
                with ZipFile(path) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 23)
                _, _, _, graph, history = load_snapshot(path, include_feature_graph=True, include_graph_history=True)
                selected = graph if mode == 'live' else FeatureGraph.from_data(history[mode][-1])
                self.assertEqual(selected.latest_solid_id, feature.id)
                expect_pose(self, original, selected, moving, fixed, (2., -6.), 88.)
                with self.assertRaisesRegex(ValueError, 'Planar Joint data version'):
                    load_snapshot(directory / f'{mode}-forced-v22.fcad')
            bad = directory / 'malformed-v23.fcad'
            with ZipFile(directory / 'live-v23.fcad') as archive, ZipFile(bad, 'w') as dest:
                for entry in archive.namelist():
                    content = archive.read(entry)
                    if entry == 'manifest.json':
                        data = json.loads(content)
                        step = next(item for item in data['feature_graph']['features'] if item['id'] == feature.id)
                        step['parameters'][PLANAR_DRIVE_XY].append(4)
                        content = json.dumps(data)
                    dest.writestr(entry, content)
            with self.assertRaisesRegex(ValueError, 'exactly two'):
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
        base, moving, fixed, _, circular = fixture()
        manager.install_parametric_graph(base)
        manager.document_units = 'in'

        def select(dialog):
            self.assertTrue(dialog.planar)
            self.assertIsNone(dialog.mode)
            self.assertIsNone(dialog.travel)
            self.assertEqual(len(dialog.offsets), 2)
            self.assertEqual(dialog.offsets[0].suffix(), ' in')
            self.assertEqual(dialog.moving.findData(circular.id), -1)
            self.assertEqual(dialog.stationary.findData(circular.id), -1)
            dialog.moving.setCurrentIndex(dialog.moving.findData(moving.id))
            dialog.stationary.setCurrentIndex(dialog.stationary.findData(fixed.id))
            self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
            return QtWidgets.QDialog.Accepted

        with patch.object(RigidJointDialog, 'exec', new=select):
            self.assertTrue(owner.create_planar_joint())
        original = manager.parametric_graph
        feature = original.features[-1]
        self.assertIs(original.latest_solid, base.latest_solid)
        editor = owner.timeline_feature_editor(feature, original)
        actor = 'rigid_joint_adjustment_preview'

        def edit(dialog, outcome):
            self.assertEqual(dialog.windowTitle(), 'Drive Planar Joint')
            dialog.offsets[0].setValue(.25)
            dialog.offsets[1].setValue(-.5)
            dialog.angle.setValue(53.)
            dialog.preview.setChecked(True)
            self.assertIn(actor, plotter.actors, dialog.message.text())
            self.assertFalse(plotter.actors[actor].GetPickable())
            self.assertIs(manager.parametric_graph, original)
            expect_pose(self, base, dialog.candidate, moving, fixed, (6.35, -12.7), 53.)
            return outcome

        with patch.object(RigidJointDialog, 'exec', new=lambda dialog: edit(dialog, QtWidgets.QDialog.Rejected)):
            self.assertFalse(editor())
        self.assertIs(manager.parametric_graph, original)
        self.assertNotIn(actor, plotter.actors)
        with patch.object(RigidJointDialog, 'exec', new=lambda dialog: edit(dialog, QtWidgets.QDialog.Accepted)):
            self.assertTrue(editor())
        self.assertNotIn(actor, plotter.actors)
        expect_pose(self, base, manager.parametric_graph, moving, fixed, (6.35, -12.7), 53.)
        self.assertTrue(manager.undo_solid())
        expect_pose(self, base, manager.parametric_graph, moving, fixed, (0., 0.), 0.)
        self.assertTrue(manager.redo_solid())
        expect_pose(self, base, manager.parametric_graph, moving, fixed, (6.35, -12.7), 53.)
