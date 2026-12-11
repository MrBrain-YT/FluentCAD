"""Slider's signed length settings persist and constrain exact native assembly poses."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import pyvista as pv
from PySide6 import QtWidgets

from test_revolute_joint import with_rigid
from test_rigid_group import fixture as group_fixture, joined as group_joined
from test_slider_joint import assert_pose, fixture, with_slider
from UI.main.content import LayoutManager
from UI.main.rigid_joint_dialog import RigidJointDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import JOINT_PLANE_METHOD
from UI.model.rigid_joint import (SLIDER_DRIVE_DISTANCE, SLIDER_LIMITS,
                                  drive_slider_joint, prepare_slider_joint)
from UI.model.snapshot import load_snapshot, save_snapshot


LIMITS = {'minimum': -13., 'maximum': -4., 'rest': -10.}


def stored(graph, joint):
    return next(entry.parameters for entry in graph.features if entry.id == joint.id)


def archives(directory):
    base, moving, stationary, _ = fixture(tilt=(22., -37., 51.))
    slider, joint = with_slider(base, moving, stationary)
    limited = drive_slider_joint(slider, joint.id, -13., limits=LIMITS)
    group_base, group_anchor, group_movers, _, _ = group_fixture()
    group, _ = group_joined(group_base, group_anchor, group_movers)

    plane = Feature.create('Draft plane', 'datum_plane',
                           {'method': JOINT_PLANE_METHOD, 'origin_id': moving.id}, joint.id)
    sketch = Feature.create('Draft sketch', 'planar_sketch', {'entities': []}, plane.id)
    expanded = limited.inserting(len(limited.features), (plane, sketch))
    for version in (19, 25):
        for state in ('live', 'undo', 'redo', 'draft'):
            active = limited if state == 'live' else slider
            path = directory / f'{state}-v{version}.fcad'
            save_snapshot(path, active.latest_solid, [], [], feature_graph=active,
                          graph_history={'undo': [*([group.to_data()] if version == 25 else []),
                                                  *([limited.to_data()] if state == 'undo' else [])],
                                         'redo': [limited.to_data()] if state == 'redo' else []},
                          sketch_draft={'graph': expanded.to_data(), 'sketch_id': sketch.id, 'is_new': True}
                          if state == 'draft' else None)
    save_snapshot(directory / 'unlimited-v25.fcad', slider.latest_solid, [], [], feature_graph=slider,
                  graph_history={'undo': [group.to_data()], 'redo': []})
    return base, moving, stationary, joint


class SliderMotionLimitsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_inclusive_signed_bounds_one_sided_rest_and_transparent_removal(self):
        base, moving, fixed, sibling = fixture(tilt=(11, 31, -25))
        before, rigid = with_rigid(base, sibling)
        graph, joint = with_slider(before, moving, fixed)
        limited = drive_slider_joint(graph, joint.id, -4., limits=LIMITS)
        assert_pose(self, before, limited, moving, fixed, -4.)
        at_min = drive_slider_joint(limited, joint.id, -13.)
        assert_pose(self, before, at_min, moving, fixed, -13.)
        self.assertEqual(stored(at_min, joint)[SLIDER_LIMITS], LIMITS)
        self.assertTrue(before.latest_solid.solids()[4].is_same(at_min.latest_solid.solids()[4]))
        self.assertEqual([item.id for item in at_min.deletion_order(rigid.id)], [rigid.id])
        for bad, message in ((-13.000000001, 'below'), (-3.999999999, 'above')):
            with self.assertRaisesRegex(ValueError, message):
                drive_slider_joint(at_min, joint.id, bad)
        for bad in ({'minimum': True}, {'maximum': float('inf')}, {'rest': 1_000_001},
                    {'minimum': 2, 'maximum': 1}, {'minimum': 2., 'rest': -1.}, {'angle': 20.}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                drive_slider_joint(graph, joint.id, 0., limits=bad)
        with self.assertRaisesRegex(ValueError, 'below'):
            prepare_slider_joint(base, moving.id, fixed.id, limits={'minimum': 1.})
        self.assertEqual(prepare_slider_joint(base, moving.id, fixed.id, distance=1.,
                                             limits={'minimum': 1., 'maximum': 1.})[1][SLIDER_DRIVE_DISTANCE], 1.)
        with self.assertRaisesRegex(ValueError, 'Omit empty'):
            graph.replacing(replace(joint, parameters={**joint.parameters, SLIDER_LIMITS: {}}))
        one_sided = drive_slider_joint(limited, joint.id, 29., limits={'minimum': -13., 'rest': 25.})
        assert_pose(self, before, one_sided, moving, fixed, 29.)
        unrestricted = drive_slider_joint(one_sided, joint.id, -50., limits={})
        self.assertNotIn(SLIDER_LIMITS, stored(unrestricted, joint))
        assert_pose(self, before, unrestricted, moving, fixed, -50.)

    def test_archives_replay_exactly_and_reject_inconsistent_persisted_drive(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            base, moving, fixed, joint = archives(directory)
            for version in (19, 25):
                for mode in ('live', 'undo', 'redo', 'draft'):
                    path = directory / f'{mode}-v{version}.fcad'
                    with ZipFile(path) as archive:
                        self.assertEqual(json.loads(archive.read('manifest.json'))['version'], version)
                    _, _, _, graph, history, draft = load_snapshot(
                        path, include_feature_graph=True, include_graph_history=True, include_sketch_draft=True)
                    replay = graph if mode == 'live' else draft[0] if mode == 'draft' else FeatureGraph.from_data(history[mode][-1])
                    self.assertEqual(stored(replay, joint)[SLIDER_LIMITS], LIMITS)
                    assert_pose(self, base, replay, moving, fixed, -13., same_topology=False)
                    with self.assertRaisesRegex(ValueError, 'above'):
                        drive_slider_joint(replay, joint.id, 0.)
            forged = directory / 'bad-draft.fcad'
            with ZipFile(directory / 'draft-v25.fcad') as source, ZipFile(forged, 'w') as output:
                for name in source.namelist():
                    data = source.read(name)
                    if name == 'manifest.json':
                        value = json.loads(data)
                        entry = next(item for item in value['sketch_draft']['graph']['features'] if item['id'] == joint.id)
                        entry['parameters'][SLIDER_DRIVE_DISTANCE] = -40.
                        data = json.dumps(value)
                    output.writestr(name, data)
            with self.assertRaisesRegex(ValueError, 'below'):
                load_snapshot(forged)

    def test_rest_preserves_exact_millimeters_even_if_same_imperial_display_value(self):
        base, moving, fixed, _ = fixture()
        graph, joint = with_slider(base, moving, fixed)
        current, rest = -25.4000000002, -25.4000000003
        manager = Mock(document_units='in')
        limited = drive_slider_joint(graph, joint.id, current, limits={'rest': rest})
        dialog = RigidJointDialog(limited, editing=limited.features[-1], slider=True, manager=manager)
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.travel.value(), -1.)
        self.assertEqual(dialog.limit_fields['rest'][1].value(), -1.)
        dialog.rest_button.click()
        self.assertEqual(dialog.travel.value(), -1.)
        self.assertEqual(stored(dialog.candidate, joint)[SLIDER_DRIVE_DISTANCE], rest)
        self.assertEqual(stored(limited, joint)[SLIDER_DRIVE_DISTANCE], current)
        dialog.travel.setValue(-.75)
        self.assertAlmostEqual(stored(dialog.candidate, joint)[SLIDER_DRIVE_DISTANCE], -19.05)

    def test_native_timeline_inches_rest_preview_cancel_single_undo_redo(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        base, moving, fixed, _ = fixture(tilt=(-29., 17., 24.))
        graph, joint = with_slider(base, moving, fixed)
        manager.install_parametric_graph(graph)
        manager.document_units = 'in'
        edit = owner.timeline_feature_editor(joint, graph)
        ghost = 'rigid_joint_adjustment_preview'

        def update(dialog, result):
            self.assertTrue(dialog.slider)
            self.assertIsNone(dialog.angle)
            self.assertEqual(dialog.travel.suffix(), ' in')
            for field, value in (('minimum', -.75), ('maximum', -.25), ('rest', -.5)):
                enabled, spin, _ = dialog.limit_fields[field]
                self.assertEqual(spin.suffix(), ' in')
                spin.setValue(value)
                enabled.setChecked(True)
            self.assertEqual(dialog.travel.value(), 0.)
            self.assertFalse(dialog.confirm.isEnabled())
            self.assertIn('above the maximum', dialog.message.text())
            dialog.rest_button.click()
            self.assertEqual(dialog.travel.value(), -.5)
            self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
            dialog.preview.setChecked(True)
            self.assertIn(ghost, scene.actors)
            self.assertFalse(scene.actors[ghost].GetPickable())
            self.assertIs(manager.parametric_graph, graph)
            assert_pose(self, base, dialog.candidate, moving, fixed, -12.7)
            return result

        with patch.object(RigidJointDialog, 'exec', new=lambda dialog: update(dialog, QtWidgets.QDialog.Rejected)):
            self.assertFalse(edit())
        self.assertNotIn(ghost, scene.actors)
        self.assertIs(manager.parametric_graph, graph)
        with patch.object(RigidJointDialog, 'exec', new=lambda dialog: update(dialog, QtWidgets.QDialog.Accepted)):
            self.assertTrue(edit())
        self.assertNotIn(ghost, scene.actors)
        actual = stored(manager.parametric_graph, joint)[SLIDER_LIMITS]
        for key, value in zip(('minimum', 'maximum', 'rest'), (-19.05, -6.35, -12.7), strict=True):
            self.assertAlmostEqual(actual[key], value)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(SLIDER_LIMITS, stored(manager.parametric_graph, joint))
        assert_pose(self, base, manager.parametric_graph, moving, fixed, 0., same_topology=False)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(actual, stored(manager.parametric_graph, joint)[SLIDER_LIMITS])
        assert_pose(self, base, manager.parametric_graph, moving, fixed, -12.7, same_topology=False)
