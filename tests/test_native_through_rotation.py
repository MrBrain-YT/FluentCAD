"""Reviewed rotations preserve each native passage mouth plane."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.move_native_through import MOVE_NATIVE_THROUGH, NATIVE_THROUGH_ROTATION, NATIVE_THROUGH_ROTATION_ARCHIVE, move_native_through
from UI.model.snapshot import load_snapshot, save_snapshot
from test_heal_native_through import body_pair, through_faces, through_recipe
from test_round_face_modifications import _frozen
import test_zz_heal_blind_pockets as viewport_fixture

ZERO = [0., 0., 0.]
PIVOT = [0., -4., 0.]


def independent_witness(degrees, translation=ZERO):
    t = math.radians(degrees)
    return body_pair(False, -4. * math.sin(t) + translation[0], -4. + 4. * math.cos(t) + translation[1])[0]


class NativeThroughRotationTest(unittest.TestCase):
    def assert_shape(self, moved, expected):
        self.assertTrue(moved.is_valid)
        self.assertEqual(len(moved.faces()), len(expected.faces()))
        shared = cad.Compound(BRepAlgoAPI_Common(moved.wrapped, expected.wrapped).Shape())
        self.assertAlmostEqual(shared.volume, expected.volume, delta=1.e-8 * expected.volume)

    def test_exact_rotation_and_translation_respect_original_pivot_and_both_caps(self):
        before, _ = body_pair(False)
        for degrees, delta in ((30., ZERO), (-27., (-.15, -.5, 0.))):
            with self.subTest(degrees=degrees):
                result = move_native_through(before, through_faces(before), delta, (0., 0., degrees), PIVOT,
                                             allow_rotation=True)
                self.assert_shape(result, independent_witness(degrees, delta))
        with self.assertRaisesRegex(ValueError, 'without rotation'):
            move_native_through(before, through_faces(before), ZERO, (0., 0., 20.), PIVOT)

    def test_rotation_cannot_twist_a_three_mouth_passage_or_report_a_symmetric_noop(self):
        for branching, pivot, rotation, message in (
                (True, PIVOT, (0., 0., 30.), 'preserve the orientation'),
                (False, ZERO, (0., 0., 30.), 'geometry unchanged'),
                (False, PIVOT, (12., 0., 0.), 'preserve the orientation')):
            body, _ = body_pair(branching)
            with self.subTest(branching=branching, rotation=rotation), self.assertRaisesRegex(ValueError, message):
                move_native_through(body, through_faces(body), ZERO, rotation, pivot, allow_rotation=True)

    def test_rotation_mode_archive_downgrade_and_angle_replay(self):
        before, _ = body_pair(False)
        root = _frozen(before)
        graph = FeatureGraph([root], {'turn': '30 deg'})
        params = {'target_faces': through_recipe(graph, root)['target_faces'], MOVE_NATIVE_THROUGH: True,
                  NATIVE_THROUGH_ROTATION: True, 'translation': ZERO, 'rotation': [0., 0., 'turn'], 'pivot': PIVOT}
        step = Feature.create('Rotate tapered passage', 'move_planar_faces', params, root.id)
        built = graph.inserting(len(graph.features), [step])
        self.assert_shape(built.latest_solid.solids()[0], independent_witness(30.))
        with TemporaryDirectory() as loc:
            file = Path(loc, 'turn.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(file) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            m = json.loads(files['manifest.json'])
            self.assertEqual(m['version'], NATIVE_THROUGH_ROTATION_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id), step)
            loaded.set_parameters({'turn': '40 deg'})
            self.assert_shape(loaded.latest_solid.solids()[0], independent_witness(40.))
            m['version'] -= 1
            files['manifest.json'] = json.dumps(m)
            with zipfile.ZipFile(file, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'native passage rotation archive'):
                load_snapshot(file)


class NativeThroughRotationViewportTest(unittest.TestCase):
    setUp = viewport_fixture.BlindPocketHealViewportTest.setUp
    close_dialog = viewport_fixture.BlindPocketHealViewportTest.close_dialog
    close_owned = viewport_fixture.BlindPocketHealViewportTest.close_owned

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_move_faces_rotation_opt_in_reopens_and_keeps_original_undo(self):
        before, _ = body_pair(False)
        root = _frozen(before)
        graph = FeatureGraph([root])
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        desired = through_faces(manager.current_part)
        indices = {i for i, face in enumerate(manager.current_part.faces()) if any(face.is_same(p) for p in desired)}
        manager.selected_face_ids = indices
        manager.selected_face_id = min(indices)
        dialog = owner.open_face_edit('move_planar_faces')
        self.addCleanup(self.close_owned, dialog)
        dialog.move_openings.setChecked(True)
        dialog.move_native_through.setChecked(True)
        self.assertFalse(dialog.rotate_native_through.isHidden())
        dialog.motion['pivot'][1].setValue(-4.)
        dialog.motion['rotation'][2].setValue(30.)
        self.assertFalse(dialog.ok.isEnabled())
        dialog.rotate_native_through.setChecked(True)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertIs(manager.parametric_graph, graph)
        dialog.ok.click()
        step = manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[NATIVE_THROUGH_ROTATION])
        editor = owner.edit_feature_settings(step)
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.rotate_native_through.isChecked())
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
