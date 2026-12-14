"""Preview the actual rigid motion and persist independent limits on all new axes."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

import test_ball_joint as ball
import test_cylindrical_joint as cylindrical
import test_pin_slot_joint as pin
import test_planar_joint as planar
import test_revolute_joint as revolute
import test_slider_joint as slider
from UI.main.content import LayoutManager
from UI.main.joint_animation import JointAnimationDialog, NativeJointPlayback
from UI.main.rigid_joint_dialog import RigidJointDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_animation import IsolatedMotion
from UI.model.joint_origin import live_joint_frame
from UI.model.rigid_joint import (
    EXTENDED_MOTION_LIMITS, drive_ball_joint, drive_cylindrical_joint,
    drive_pin_slot_joint, drive_planar_joint, drive_slider_joint,
)
from UI.model.snapshot import load_snapshot, save_snapshot

TILT = (29., -21., 44.)


def fixtures():
    base, moving, fixed, _ = slider.fixture(tilt=TILT)
    slid, slide = slider.with_slider(base, moving, fixed, distance=-3.5)
    cyl, wrap = cylindrical.jointed(base, moving, fixed, distance=5.5, angle=-34.)
    yield slid, slide, moving, lambda g, k, v: drive_slider_joint(g, k, v['travel'])
    yield cyl, wrap, moving, lambda g, k, v: drive_cylindrical_joint(g, k, v['travel'], v['twist'])
    base, moving, fixed, _ = pin.fixture(tilt=TILT)
    pinned, joint = pin.joined(base, moving, fixed, distance=-3., angle=42.)
    yield pinned, joint, moving, lambda g, k, v: drive_pin_slot_joint(g, k, v['travel'], v['twist'])
    base, moving, fixed, _, _ = planar.fixture(tilt=TILT)
    placed, joint = planar.joined(base, moving, fixed, xy=(1., -6.), angle=-57.)
    yield placed, joint, moving, lambda g, k, v: drive_planar_joint(g, k, (v['x'], v['y']), v['twist'])
    base, moving, fixed, _ = revolute.fixture(tilt=TILT)
    swivel, joint = ball.joined(base, moving, fixed, (20., -49., 71.))
    yield swivel, joint, moving, lambda g, k, v: drive_ball_joint(g, k, (v['rx'], v['ry'], v['rz']))


class IsolatedJointPlaybackTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_exact_relative_transform_matches_solved_geometry_at_nonzero_poses(self):
        for graph, feature, moving, drive in fixtures():
            with self.subTest(kind=feature.kind):
                plan = IsolatedMotion(graph, feature)
                self.assertEqual(plan.indices, (1, 2))
                raw = graph.to_data()
                saved = plan.pose_at(0.)
                for axis in [None, *(coord.key for coord in plan.axes)]:
                    values = plan.pose_at(.37, axis)
                    if axis:
                        self.assertEqual({key: n for key, n in values.items() if key != axis},
                                         {key: n for key, n in saved.items() if key != axis})
                    newer = drive(graph, feature.id, values)
                    rigid = plan.relative_location(values)
                    bodies = graph.latest_solid.solids()
                    altered = newer.latest_solid.solids()
                    for index in plan.indices:
                        transformed = bodies[index].moved(rigid)
                        np.testing.assert_allclose(tuple(altered[index].center()), tuple(transformed.center()), atol=1e-8)
                        actual = np.asarray(sorted(tuple(v.center()) for v in altered[index].vertices()))
                        reference = np.asarray(sorted(tuple(v.center()) for v in transformed.vertices()))
                        # Lexicographic order can differ for coincident projected coordinates.
                        self.assertLess(float(np.max(np.min(np.linalg.norm(
                            actual[:, None, :] - reference[None, :, :], axis=2), axis=1))), 1.e-7)
                    self.assertTrue(altered[0].is_same(bodies[0]))
                    before = live_joint_frame(graph, moving.id)
                    after = live_joint_frame(newer, moving.id)
                    expected = rigid * before.location
                    np.testing.assert_allclose(tuple(after.origin), tuple(expected.position), atol=1.e-8)
                self.assertEqual(graph.to_data(), raw)

    def test_qt_timer_and_timeline_menu_reuse_display_actors_and_restore_saved_view(self):
        base, moving, fixed, _ = pin.fixture(tilt=TILT)
        graph, feature = pin.joined(base, moving, fixed, distance=4., angle=63.)
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = ActionManager(scene)
        manager.install_parametric_graph(graph, reset_history=True)
        before = manager.current_part
        camera = scene.camera
        original_clip = camera.GetClippingRange()
        original_actor = scene.actors['main_part']
        old_pose = graph.to_data()
        clock = [200.]
        preview = NativeJointPlayback(manager, graph, feature, clock=lambda: clock[0])
        self.addCleanup(preview.stop)
        preview.selected = 'travel'
        signals = []
        preview.pose_changed.connect(signals.append)
        with patch.object(FeatureGraph, '_build', side_effect=AssertionError('preview replayed native graph')):
            self.assertTrue(preview.play())
            selected = preview.preview.actors['moving']
            mesh = selected.GetMapper().GetInput()
            clock[0] += .66
            preview.timer.timeout.emit()
            self.assertIs(selected, preview.preview.actors['moving'])
            self.assertIs(mesh, selected.GetMapper().GetInput())
            self.assertAlmostEqual(signals[-1]['twist'], 63.)
            self.assertNotAlmostEqual(signals[-1]['travel'], 4.)
        candidate = drive_pin_slot_joint(graph, feature.id, signals[-1]['travel'], 63.)
        for index in (1, 2):
            center = manager.current_part.solids()[index].center()
            observed = selected.GetMatrix().MultiplyPoint((*tuple(center), 1.))[:3]
            np.testing.assert_allclose(observed, tuple(candidate.latest_solid.solids()[index].center()), atol=1.e-8)
        preview.stop()
        self.assertFalse(manager.interaction_locked)
        self.assertIs(original_actor, scene.actors['main_part'])
        self.assertTrue(original_actor.GetVisibility())
        self.assertEqual(camera.GetClippingRange(), original_clip)
        self.assertIs(before, manager.current_part)
        self.assertEqual(graph.to_data(), old_pose)
        self.assertFalse(manager.graph_undo or manager.graph_redo)

        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        owner.action_manager = manager
        owner.timeline_widget = QtWidgets.QListWidget(owner.window)
        owner.timeline_groups = []
        owner.timeline_browser_key = Mock(return_value=None)
        for item in graph.features:
            row = QtWidgets.QListWidgetItem(item.name, owner.timeline_widget)
            row.setData(QtCore.Qt.UserRole, item.id)
        owner.execute_timeline_menu = lambda menu, _: next(a for a in menu.actions()
                                                          if a.objectName() == 'timelineAnimateJoint')
        observed = []
        timer = QtCore.QTimer(singleShot=True, interval=0)
        def inspect():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, JointAnimationDialog):
                ticks = []
                dialog.playback.pose_changed.connect(ticks.append)
                QtTest.QTest.qWait(85)
                observed.append((dialog.axis.count(), len(ticks), dialog.playback.timer.isActive()))
                dialog.reject()
            elif dialog is not None:
                dialog.reject()
        timer.timeout.connect(inspect)
        timer.start()
        try:
            owner.parametric_context_menu(len(graph.features) - 1, QtCore.QPoint())
        finally:
            timer.stop()
        self.assertEqual(len(observed), 1)
        self.assertEqual(observed[0][0], 3)
        self.assertGreater(observed[0][1], 0)
        self.assertTrue(observed[0][2])
        self.assertFalse(manager.interaction_locked)
        self.assertTrue(original_actor.GetVisibility())
        self.assertFalse(any(name.startswith('fluent_joint_playback_') for name in scene.actors))

    def test_later_independent_joint_and_datum_do_not_animate_other_bodies(self):
        base, moving, fixed, sibling = slider.fixture(tilt=TILT)
        graph, feature = slider.with_slider(base, moving, fixed, distance=4.)
        with_sibling, rigid = revolute.with_rigid(graph, sibling)
        mark = Feature.create('Unrelated datum', 'datum_plane', {'origin': [0., 0., 4.]})
        later = with_sibling.inserting(len(with_sibling.features), [mark])
        self.assertIn(rigid.id, later.results)
        self.assertEqual(IsolatedMotion(later, feature).indices, (1, 2))
        moved = Feature.create('Move after joint', 'move', {'translation': [1., 0., 0.]}, rigid.id)
        with self.assertRaisesRegex(ValueError, 'Suppress or remove'):
            later.inserting(len(later.features), [moved])

    def test_persisted_one_sided_and_fixed_coordinates_are_respected(self):
        base, moving, fixed, _, _ = planar.fixture(tilt=TILT)
        graph, feature = planar.joined(base, moving, fixed, xy=(2., -6.), angle=29.)
        limited = drive_planar_joint(graph, feature.id, (2., -6.), 29., limits={
            'x': {'minimum': -4., 'rest': 1.}, 'y': {'minimum': -6., 'maximum': -6.},
            'twist': {'maximum': 40.},
        })
        sweep = IsolatedMotion(limited, limited.feature_step(feature.id))
        self.assertEqual(sweep.pose_at(0.), {'x': 2., 'y': -6., 'twist': 29.})
        for elapsed in (0., .43, 6., 25.3, 3600.):
            pose = sweep.pose_at(elapsed)
            self.assertGreaterEqual(pose['x'], -4.)
            self.assertEqual(pose['y'], -6.)
            self.assertLessEqual(pose['twist'], 40.)
        with self.assertRaisesRegex(ValueError, 'above the maximum'):
            drive_planar_joint(limited, feature.id, (2., -6.), 40.1)
        with self.assertRaisesRegex(ValueError, 'outside the permitted interval'):
            drive_planar_joint(graph, feature.id, (2., -6.), 29., limits={'x': {'minimum': 0., 'rest': -1.}})
        cleared = drive_planar_joint(limited, feature.id, (2., -6.), 75., limits={})
        self.assertNotIn(EXTENDED_MOTION_LIMITS, cleared.feature_step(feature.id).parameters)

    def test_limits_v70_include_undo_redo_and_protect_old_header(self):
        base, moving, fixed, _ = revolute.fixture(tilt=TILT)
        graph, feature = ball.joined(base, moving, fixed, (20., -49., 71.))
        limits = {'rx': {'maximum': 30.}, 'ry': {'minimum': -50., 'rest': -47.},
                  'rz': {'minimum': 30., 'maximum': 250.}}
        changed = drive_ball_joint(graph, feature.id, (20., -49., 71.), limits=limits)
        self.assertEqual(changed.feature_step(feature.id).parameters[EXTENDED_MOTION_LIMITS], limits)
        with self.assertRaisesRegex(ValueError, 'above the maximum'):
            drive_ball_joint(changed, feature.id, (40., -49., 71.))
        with self.assertRaisesRegex(ValueError, 'Invalid independent'):
            drive_ball_joint(changed, feature.id, (20., -49., 71.), limits={'x': {'maximum': 40.}})
        moved = drive_ball_joint(changed, feature.id, (20., -47., 230.))
        self.assertEqual(moved.feature_step(feature.id).parameters[EXTENDED_MOTION_LIMITS], limits)

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'Limited assembly.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph,
                          graph_history={'undo': [changed.to_data()], 'redo': [moved.to_data()]})
            with ZipFile(path) as archive:
                entries = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], 70)
            history = load_snapshot(path, include_graph_history=True)[-1]
            self.assertEqual(history['undo'][0], changed.to_data())
            self.assertEqual(history['redo'][0], moved.to_data())
            replayed = FeatureGraph.from_data(history['redo'][0])
            self.assertEqual(replayed.to_data(), moved.to_data())
            manifest['version'] = 69
            entries['manifest.json'] = json.dumps(manifest)
            with ZipFile(path, 'w') as archive:
                for name, data in entries.items():
                    archive.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'independent joint motion limits'):
                load_snapshot(path)

    def test_edit_planar_limits_rest_uses_document_units_and_requires_apply(self):
        base, moving, fixed, _, _ = planar.fixture(tilt=TILT)
        graph, feature = planar.joined(base, moving, fixed, xy=(3., -4.), angle=-20.)
        locked = drive_planar_joint(graph, feature.id, (3., -4.), -20., limits={
            'x': {'maximum': 25.4, 'rest': 12.7},
            'y': {'minimum': -15.},
            'twist': {'minimum': -90.},
        })
        old_data = locked.to_data()
        manager = Mock(document_units='in')
        dialog = RigidJointDialog(locked, editing=locked.feature_step(feature.id), manager=manager, planar=True)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog._motion_controls['x'][0]['maximum'][1].value(), 1.)
        dialog._motion_controls['x'][2].click()
        self.assertAlmostEqual(dialog.offsets[0].value(), .5)
        self.assertEqual(dialog.candidate.feature_step(feature.id).parameters['drive_in_plane'], [12.7, -4.])
        self.assertEqual(dialog.candidate.feature_step(feature.id).parameters['drive_angle'], -20.)
        self.assertEqual(locked.to_data(), old_data)
        dialog.offsets[0].setValue(1.2)
        self.assertFalse(dialog.confirm.isEnabled())
        self.assertIn('above the maximum', dialog.message.text())
        dialog.reject()
