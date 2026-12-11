"""Independent native axial and twist limits for a cylindrical joint."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import pyvista as pv
from PySide6 import QtWidgets

from test_cylindrical_joint import assert_pose, fixture, jointed
from test_cylindrical_surface_thicken import feature as thickness_step, source_graph as surface_graph
from test_revolute_joint import with_rigid
from UI.main.content import LayoutManager
from UI.main.rigid_joint_dialog import RigidJointDialog
from UI.model.ActionManager import ActionManager
from UI.model.cylindrical_surface_thicken import SYMMETRIC_CYLINDRICAL_THICKEN_KIND
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import JOINT_PLANE_METHOD
from UI.model.rigid_joint import (CYLINDRICAL_LIMITS, REVOLUTE_DRIVE_ANGLE, SLIDER_DRIVE_DISTANCE,
                                  drive_cylindrical_joint, prepare_cylindrical_joint)
from UI.model.snapshot import load_snapshot, save_snapshot


LIMITS = {'travel': {'minimum': -18., 'maximum': -4., 'rest': -10.},
          'twist': {'minimum': 213., 'maximum': 360., 'rest': 225.}}


def stored(graph, feature):
    return next(entry.parameters for entry in graph.features if entry.id == feature.id)


def archives(directory):
    base, moving, fixed, _ = fixture(tilt=(22, -37, 51))
    stock, feature = jointed(base, moving, fixed)
    limited = drive_cylindrical_joint(stock, feature.id, -18., 360., limits=LIMITS)
    shell, _, skin = surface_graph()
    thickness = replace(thickness_step(shell, skin), kind=SYMMETRIC_CYLINDRICAL_THICKEN_KIND)
    v26 = shell.inserting(len(shell.features), (thickness,))
    if thickness.id not in v26.results:
        raise AssertionError(v26.blocked[thickness.id])
    plane = Feature.create('Draft plane', 'datum_plane',
                           {'method': JOINT_PLANE_METHOD, 'origin_id': moving.id}, feature.id)
    sketch = Feature.create('Draft sketch', 'planar_sketch', {'entities': []}, plane.id)
    expanded = limited.inserting(len(limited.features), (plane, sketch))
    for version in (21, 26):
        for mode in ('live', 'undo', 'redo', 'draft'):
            graph = limited if mode == 'live' else stock
            path = directory / f'{mode}-v{version}.fcad'
            save_snapshot(path, graph.latest_solid, [], [], feature_graph=graph,
                          graph_history={'undo': [*([v26.to_data()] if version == 26 else []),
                                                  *([limited.to_data()] if mode == 'undo' else [])],
                                         'redo': [limited.to_data()] if mode == 'redo' else []},
                          sketch_draft={'graph': expanded.to_data(), 'sketch_id': sketch.id, 'is_new': True}
                          if mode == 'draft' else None)
    save_snapshot(directory / 'unlimited-v26.fcad', stock.latest_solid, [], [], feature_graph=stock,
                  graph_history={'undo': [v26.to_data()], 'redo': []})
    return base, moving, fixed, feature


class CylindricalMotionLimitsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_isolated_numeric_bounds_nonwrapping_rejection_and_identity(self):
        base, moving, fixed, sibling = fixture(tilt=(20, -28, 47))
        peers, _ = with_rigid(base, sibling)
        stock, joint = jointed(peers, moving, fixed)
        limited = drive_cylindrical_joint(stock, joint.id, -18., 360., limits=LIMITS)
        pos = drive_cylindrical_joint(limited, joint.id, -4., 213.)
        assert_pose(self, peers, limited, moving, fixed, -18., 360.)
        assert_pose(self, peers, pos, moving, fixed, -4., 213.)
        self.assertEqual(stored(limited, joint)[REVOLUTE_DRIVE_ANGLE], 360.)
        self.assertEqual(stored(pos, joint)[CYLINDRICAL_LIMITS], LIMITS)
        self.assertTrue(peers.latest_solid.solids()[4].is_same(pos.latest_solid.solids()[4]))
        for distance, twist, message in (
                (-18.000000001, 240., 'distance is below'), (-3.999999999, 240., 'distance is above'),
                (-8., 212.999999999, 'angle is below'), (-8., -135., 'angle is below')):
            with self.subTest(angles=(distance, twist)), self.assertRaisesRegex(ValueError, message):
                drive_cylindrical_joint(limited, joint.id, distance, twist)
        with self.assertRaisesRegex(ValueError, 'angle is above'):
            drive_cylindrical_joint(limited, joint.id, -8., 300., limits={'twist': {'maximum': 299.}})
        for settings in ({'angle': {'rest': 30}}, {'travel': {'minimum': False}}, {'twist': {'minimum': 90, 'maximum': 89}},
                         {'travel': {'maximum': -3., 'rest': 0.}}, {'twist': {'rest': float('nan')}}):
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                drive_cylindrical_joint(limited, joint.id, -8., 225., limits=settings)
        with self.assertRaisesRegex(ValueError, 'angle is below'):
            prepare_cylindrical_joint(base, moving.id, fixed.id, limits={'twist': {'minimum': 14.}})
        with self.assertRaisesRegex(ValueError, 'Omit empty'):
            stock.replacing(replace(joint, parameters={**joint.parameters,
                                                        CYLINDRICAL_LIMITS: {'travel': None, 'twist': {'rest': 0.}}}))
        linear = drive_cylindrical_joint(pos, joint.id, -22., -359., limits={'travel': {'maximum': -4.}})
        assert_pose(self, peers, linear, moving, fixed, -22., -359.)
        twist = drive_cylindrical_joint(pos, joint.id, 0., 360., limits={'twist': {'maximum': 360., 'rest': 270.}})
        self.assertIs(twist.latest_solid, peers.latest_solid)
        self.assertEqual(stored(twist, joint)[REVOLUTE_DRIVE_ANGLE], 360.)
        free = drive_cylindrical_joint(twist, joint.id, 0., 0., limits={})
        self.assertIs(free.latest_solid, peers.latest_solid)
        self.assertNotIn(CYLINDRICAL_LIMITS, stored(free, joint))

    def test_v21_and_v26_exact_reopen_validate_limits_through_all_archive_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            base, moving, fixed, joint = archives(directory)
            for version in (21, 26):
                for mode in ('live', 'undo', 'redo', 'draft'):
                    path = directory / f'{mode}-v{version}.fcad'
                    with ZipFile(path) as archive:
                        self.assertEqual(json.loads(archive.read('manifest.json'))['version'], version)
                    _, _, _, graph, history, draft = load_snapshot(
                        path, include_feature_graph=True, include_graph_history=True, include_sketch_draft=True)
                    replay = graph if mode == 'live' else draft[0] if mode == 'draft' else FeatureGraph.from_data(history[mode][-1])
                    self.assertEqual(stored(replay, joint)[CYLINDRICAL_LIMITS], LIMITS)
                    self.assertEqual(stored(replay, joint)[REVOLUTE_DRIVE_ANGLE], 360.)
                    assert_pose(self, base, replay, moving, fixed, -18., 360.)
            forged = directory / 'bad-draft-v26.fcad'
            with ZipFile(directory / 'draft-v26.fcad') as original, ZipFile(forged, 'w') as output:
                for name in original.namelist():
                    data = original.read(name)
                    if name == 'manifest.json':
                        value = json.loads(data)
                        entry = next(item for item in value['sketch_draft']['graph']['features'] if item['id'] == joint.id)
                        entry['parameters'][REVOLUTE_DRIVE_ANGLE] = -147.
                        data = json.dumps(value)
                    output.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'angle is below'):
                load_snapshot(forged)

    def test_exact_individual_rest_states_preserve_rounded_display_precision(self):
        base, moving, fixed, _ = fixture()
        stock, joint = jointed(base, moving, fixed)
        travel, twist = -25.4000000002, 225.0000000002
        travel_rest, twist_rest = -25.4000000003, 225.0000000003
        limited = drive_cylindrical_joint(stock, joint.id, travel, twist,
                                          limits={'travel': {'rest': travel_rest}, 'twist': {'rest': twist_rest}})
        dialog = RigidJointDialog(limited, cylindrical=True, editing=limited.features[-1], manager=Mock(document_units='in'))
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.travel.value(), -1.)
        self.assertEqual(dialog.angle.value(), 225.)
        dialog._motion_controls['travel'][2].click()
        pose = stored(dialog.candidate, joint)
        self.assertEqual(pose[SLIDER_DRIVE_DISTANCE], travel_rest)
        self.assertEqual(pose[REVOLUTE_DRIVE_ANGLE], twist)
        dialog._motion_controls['twist'][2].click()
        pose = stored(dialog.candidate, joint)
        self.assertEqual(pose[SLIDER_DRIVE_DISTANCE], travel_rest)
        self.assertEqual(pose[REVOLUTE_DRIVE_ANGLE], twist_rest)
        dialog.travel.setValue(-.5)
        pose = stored(dialog.candidate, joint)
        self.assertEqual(pose[SLIDER_DRIVE_DISTANCE], -12.7)
        self.assertEqual(pose[REVOLUTE_DRIVE_ANGLE], twist_rest)

    def test_real_timeline_separate_rest_dofs_exact_units_cancel_and_one_undo(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        base, moving, fixed, _ = fixture(tilt=(-29, 16, 27))
        graph, joint = jointed(base, moving, fixed)
        manager.install_parametric_graph(graph)
        manager.document_units = 'in'
        edit = owner.timeline_feature_editor(joint, graph)
        ghost = 'rigid_joint_adjustment_preview'

        def update(dialog, result):
            self.assertTrue(dialog.cylindrical)
            tabs = dialog.findChild(QtWidgets.QTabWidget)
            self.assertEqual([tabs.tabText(i) for i in range(tabs.count())], ['Axial Travel Limits', 'Twist Limits'])
            for dof, values, suffix in [('travel', (-.75, -.25, -.5), ' in'), ('twist', (190., 275., 225.), '°')]:
                fields, _, _ = dialog._motion_controls[dof]
                for key, value in zip(('minimum', 'maximum', 'rest'), values, strict=True):
                    enabled, spin, _ = fields[key]
                    self.assertEqual(spin.suffix(), suffix)
                    spin.setValue(value)
                    enabled.setChecked(True)
            self.assertFalse(dialog.confirm.isEnabled())
            dialog._motion_controls['travel'][2].click()
            self.assertEqual(dialog.travel.value(), -.5)
            self.assertEqual(dialog.angle.value(), 0.)
            self.assertFalse(dialog.confirm.isEnabled())
            self.assertIn('angle is below', dialog.message.text())
            tabs.setCurrentIndex(1)
            dialog._motion_controls['twist'][2].click()
            self.assertEqual(dialog.angle.value(), 225.)
            self.assertEqual(dialog.travel.value(), -.5)
            self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
            dialog.preview.setChecked(True)
            self.assertIn(ghost, scene.actors)
            self.assertFalse(scene.actors[ghost].GetPickable())
            self.assertIs(manager.parametric_graph, graph)
            assert_pose(self, base, dialog.candidate, moving, fixed, -12.7, 225.)
            return result

        with patch.object(RigidJointDialog, 'exec', new=lambda dialog: update(dialog, QtWidgets.QDialog.Rejected)):
            self.assertFalse(edit())
        self.assertNotIn(ghost, scene.actors)
        self.assertIs(manager.parametric_graph, graph)
        with patch.object(RigidJointDialog, 'exec', new=lambda dialog: update(dialog, QtWidgets.QDialog.Accepted)):
            self.assertTrue(edit())
        self.assertNotIn(ghost, scene.actors)
        actual = stored(manager.parametric_graph, joint)
        self.assertAlmostEqual(actual[SLIDER_DRIVE_DISTANCE], -12.7)
        self.assertEqual(actual[REVOLUTE_DRIVE_ANGLE], 225.)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(CYLINDRICAL_LIMITS, stored(manager.parametric_graph, joint))
        assert_pose(self, base, manager.parametric_graph, moving, fixed, 0., 0.)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(stored(manager.parametric_graph, joint), actual)
        assert_pose(self, base, manager.parametric_graph, moving, fixed, -12.7, 225.)
