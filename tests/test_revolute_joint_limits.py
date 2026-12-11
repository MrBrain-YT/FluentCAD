"""Optional inclusive hinge limits, faithful signed drive state, and Rest."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from test_revolute_joint import assert_pose, fixture, with_hinge, with_rigid

import pyvista as pv
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.main.rigid_joint_dialog import RigidJointDialog
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.joint_origin import JOINT_PLANE_METHOD
from UI.model.rigid_joint import REVOLUTE_DRIVE_ANGLE, REVOLUTE_LIMITS, drive_revolute_joint, prepare_revolute_joint
from UI.model.snapshot import load_snapshot, save_snapshot


def stored(graph, joint):
    return next(item.parameters for item in graph.features if item.id == joint.id)


def archives(directory):
    model, moving, fixed, _ = fixture(tilt=(21, -32, 49))
    old, hinge = with_hinge(model, moving, fixed)
    limited = drive_revolute_joint(old, hinge.id, 225., limits={'minimum': 190., 'maximum': 275., 'rest': 210.})
    plane = Feature.create('Draft plane', 'datum_plane',
                           {'method': JOINT_PLANE_METHOD, 'origin_id': moving.id}, hinge.id)
    sketch = Feature.create('Draft', 'planar_sketch', {'entities': []}, plane.id)
    expanded = limited.inserting(len(limited.features), (plane, sketch))
    for state in ('live', 'undo', 'redo', 'draft'):
        active = limited if state == 'live' else old
        file = directory / f'{state}-v16.fcad'
        save_snapshot(file, active.latest_solid, [], [], feature_graph=active,
                      graph_history={key: [limited.to_data()] if key == state else [] for key in ('undo', 'redo')},
                      sketch_draft={'graph': expanded.to_data(), 'sketch_id': sketch.id, 'is_new': True}
                      if state == 'draft' else None)
    return model, moving, fixed, hinge


class RevoluteLimitsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_min_max_are_inclusive_and_state_does_not_wrap_at_180(self):
        model, moving, fixed, _ = fixture(tilt=(37, 12, -23))
        first, joint = with_hinge(model, moving, fixed)
        cfg = {'minimum': 190., 'maximum': 275., 'rest': 210.}
        limited = drive_revolute_joint(first, joint.id, 225., limits=cfg)
        self.assertEqual(stored(limited, joint)[REVOLUTE_DRIVE_ANGLE], 225.)
        self.assertEqual(stored(limited, joint)[REVOLUTE_LIMITS], cfg)
        for endpoint in (190., 275.):
            candidate = drive_revolute_joint(limited, joint.id, endpoint)
            self.assertEqual(stored(candidate, joint)[REVOLUTE_DRIVE_ANGLE], endpoint)
            self.assertEqual(stored(candidate, joint)[REVOLUTE_LIMITS], cfg)
            assert_pose(self, model, candidate, moving, fixed, endpoint)
        for invalid, label in [(189.9, 'below'), (275.1, 'above'), (-135., 'below')]:
            with self.assertRaisesRegex(ValueError, label):
                drive_revolute_joint(limited, joint.id, invalid)
        self.assertEqual(stored(limited, joint)[REVOLUTE_DRIVE_ANGLE], 225.)
        self.assertEqual(stored(first, joint)[REVOLUTE_DRIVE_ANGLE], 0.)
        reset = drive_revolute_joint(limited, joint.id, 225., limits=None)
        self.assertNotIn(REVOLUTE_LIMITS, stored(reset, joint))
        self.assertEqual(stored(reset, joint)[REVOLUTE_DRIVE_ANGLE], -135.)
        assert_pose(self, model, reset, moving, fixed, 225.)

    def test_one_sided_fixed_and_rest_only_settings(self):
        model, moving, fixed, sibling = fixture()
        rigid, sibling_joint = with_rigid(model, sibling)
        graph, hinge = with_hinge(rigid, moving, fixed)
        for settings, angle, invalid, word in [
                ({'minimum': -180.}, 225., -180.0001, 'minimum'),
                ({'maximum': 210.}, -350., 210.001, 'maximum'),
                ({'minimum': 90., 'maximum': 90., 'rest': 90.}, 90., 91., 'maximum')]:
            constrained = drive_revolute_joint(graph, hinge.id, angle, limits=settings)
            with self.assertRaisesRegex(ValueError, word):
                drive_revolute_joint(constrained, hinge.id, invalid)
            assert_pose(self, rigid, constrained, moving, fixed, angle)
            self.assertTrue(constrained.latest_solid.solids()[4].is_same(graph.latest_solid.solids()[4]))
            self.assertEqual(stored(constrained, sibling_joint), stored(graph, sibling_joint))
        prep_source, args = prepare_revolute_joint(rigid, moving.id, fixed.id, angle=0., limits={'rest': -225.})
        self.assertEqual(args[REVOLUTE_LIMITS], {'rest': -225.})
        self.assertEqual(prep_source, graph.features[-1].input_id)
        rest = drive_revolute_joint(graph, hinge.id, -225., limits={'rest': -225.})
        self.assertEqual(stored(rest, hinge)[REVOLUTE_DRIVE_ANGLE], -225.)
        assert_pose(self, rigid, rest, moving, fixed, -225.)

    def test_invalid_bounds_and_rest_reject_without_changing_pose(self):
        model, moving, fixed, _ = fixture()
        graph, hinge = with_hinge(model, moving, fixed, 30)
        previous = graph.to_data()
        for limits, message in [({'minimum': 40.}, 'below'), ({'maximum': 20}, 'above'),
                                ({'minimum': 45, 'maximum': -45}, 'must not exceed'),
                                ({'minimum': 0, 'maximum': 40, 'rest': 50}, 'rest angle is outside'),
                                ({'minimum': True}, 'minimum angle'),
                                ({'maximum': None}, 'maximum angle'),
                                ({'rest': float('nan')}, 'rest angle'), ({'other': 10.}, 'motion settings')]:
            with self.assertRaisesRegex(ValueError, message):
                drive_revolute_joint(graph, hinge.id, 30, limits=limits)
        self.assertEqual(graph.to_data(), previous)
        with self.assertRaisesRegex(ValueError, 'below'):
            prepare_revolute_joint(model, moving.id, fixed.id, limits={'minimum': 12.})
        illegal = replace(hinge, parameters={**hinge.parameters, REVOLUTE_LIMITS: {}})
        with self.assertRaisesRegex(ValueError, 'Omit empty'):
            graph.replacing(illegal)

    def test_v16_archives_validate_and_replay_live_history_and_draft(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            model, moving, fixed, hinge = archives(directory)
            for state in ('live', 'undo', 'redo', 'draft'):
                path = directory / f'{state}-v16.fcad'
                with ZipFile(path) as archive:
                    self.assertEqual(json.loads(archive.read('manifest.json'))['version'], 16)
                _, _, _, active, history, draft = load_snapshot(
                    path, include_feature_graph=True, include_graph_history=True, include_sketch_draft=True)
                replay = active if state == 'live' else draft[0] if state == 'draft' else FeatureGraph.from_data(history[state][-1])
                self.assertEqual(stored(replay, hinge)[REVOLUTE_DRIVE_ANGLE], 225.)
                self.assertEqual(stored(replay, hinge)[REVOLUTE_LIMITS], {'minimum': 190., 'maximum': 275., 'rest': 210.})
                assert_pose(self, model, replay, moving, fixed, 225.)
            corrupt = directory / 'bad-draft.fcad'
            with ZipFile(directory / 'draft-v16.fcad') as source, ZipFile(corrupt, 'w') as output:
                for key in source.namelist():
                    data = source.read(key)
                    if key == 'manifest.json':
                        value = json.loads(data)
                        entry = next(item for item in value['sketch_draft']['graph']['features'] if item['id'] == hinge.id)
                        entry['parameters'][REVOLUTE_DRIVE_ANGLE] = -135.
                        data = json.dumps(value)
                    output.writestr(key, data)
            with self.assertRaisesRegex(ValueError, 'below the minimum'):
                load_snapshot(corrupt)

    def test_rest_command_preserves_saved_precision_when_display_rounds_to_same_value(self):
        model, moving, fixed, _ = fixture()
        graph, hinge = with_hinge(model, moving, fixed)
        current, rest = 12.0000000002, 12.0000000003
        limited = drive_revolute_joint(graph, hinge.id, current, limits={'rest': rest})
        feature = next(entry for entry in limited.features if entry.id == hinge.id)
        dialog = RigidJointDialog(limited, editing=feature, revolute=True)
        self.assertEqual(dialog.angle.value(), 12.)
        dialog.rest_button.click()
        self.assertEqual(dialog.angle.value(), 12.)
        self.assertEqual(stored(dialog.candidate, hinge)[REVOLUTE_DRIVE_ANGLE], rest)
        self.assertEqual(stored(limited, hinge)[REVOLUTE_DRIVE_ANGLE], current)

    def test_real_timeline_edit_rest_preview_cancel_undo_and_redo(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        scene = pv.Plotter(off_screen=True)
        self.addCleanup(scene.close)
        manager = owner.action_manager = ActionManager(scene)
        model, moving, fixed, _ = fixture()
        graph, hinge = with_hinge(model, moving, fixed)
        manager.install_parametric_graph(graph)
        editor = owner.timeline_feature_editor(hinge, graph)
        ghost = 'rigid_joint_adjustment_preview'

        def update(dialog):
            self.assertTrue(dialog.revolute)
            minimum, min_value, _ = dialog.limit_fields['minimum']
            maximum, max_value, _ = dialog.limit_fields['maximum']
            rest, rest_value, _ = dialog.limit_fields['rest']
            minimum.setChecked(True)
            min_value.setValue(190.)
            maximum.setChecked(True)
            max_value.setValue(275.)
            self.assertEqual(dialog.angle.value(), 0.)
            self.assertFalse(dialog.confirm.isEnabled())
            self.assertIn('below', dialog.message.text())
            rest.setChecked(True)
            rest_value.setValue(225.)
            self.assertTrue(dialog.rest_button.isEnabled())
            dialog.rest_button.click()
            self.assertEqual(dialog.angle.value(), 225.)
            self.assertTrue(dialog.confirm.isEnabled(), dialog.message.text())
            dialog.preview.setChecked(True)
            self.assertIn(ghost, scene.actors)
            self.assertFalse(scene.actors[ghost].GetPickable())
            assert_pose(self, model, dialog.candidate, moving, fixed, 225.)
            self.assertIs(manager.parametric_graph, graph)

        def cancel(dialog):
            update(dialog)
            return QtWidgets.QDialog.Rejected

        def apply(dialog):
            update(dialog)
            return QtWidgets.QDialog.Accepted

        with patch.object(RigidJointDialog, 'exec', new=cancel):
            self.assertFalse(editor())
        self.assertIs(manager.parametric_graph, graph)
        self.assertNotIn(ghost, scene.actors)
        with patch.object(RigidJointDialog, 'exec', new=apply):
            self.assertTrue(editor())
        self.assertNotIn(ghost, scene.actors)
        self.assertEqual(stored(manager.parametric_graph, hinge)[REVOLUTE_LIMITS],
                         {'minimum': 190., 'maximum': 275., 'rest': 225.})
        assert_pose(self, model, manager.parametric_graph, moving, fixed, 225.)
        self.assertTrue(manager.undo_solid())
        self.assertNotIn(REVOLUTE_LIMITS, stored(manager.parametric_graph, hinge))
        assert_pose(self, model, manager.parametric_graph, moving, fixed, 0.)
        self.assertTrue(manager.redo_solid())
        assert_pose(self, model, manager.parametric_graph, moving, fixed, 225.)
