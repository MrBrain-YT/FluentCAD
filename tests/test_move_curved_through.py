"""A cross-drilled passage only moves by isometries of its actual exterior support."""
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
from UI.model.geometry_references import make_reference
from UI.model.heal_blind_pockets import _volume
from UI.model.move_native_through import (
    MOVE_NATIVE_THROUGH, NATIVE_THROUGH_CURVED_MOVE, NATIVE_THROUGH_CURVED_MOVE_ARCHIVE,
    NATIVE_THROUGH_ROTATION, move_native_through,
)
from UI.model.snapshot import load_snapshot, save_snapshot
from test_heal_curved_through import cross_drilled_shell, cross_wall
from test_round_face_modifications import _brep, _frozen
import test_zz_heal_blind_pockets as viewport_fixture

ZERO = [0., 0., 0.]


class MoveCurvedThroughTest(unittest.TestCase):
    def assert_shape(self, actual, wanted):
        common = cad.Compound(BRepAlgoAPI_Common(actual.wrapped, wanted.wrapped).Shape())
        self.assertTrue(actual.is_valid)
        self.assertEqual(len(actual.faces()), len(wanted.faces()))
        self.assertAlmostEqual(_volume(common), _volume(wanted), delta=5.e-8 * _volume(wanted))
        self.assertAlmostEqual(_volume(actual), _volume(wanted), delta=5.e-8 * _volume(wanted))
        self.assertEqual(max(len(face.inner_wires()) for face in actual.faces()), 3)

    def test_slide_and_spin_move_both_loops_on_unchanged_cylinder_retaining_other_aperture(self):
        before, _ = cross_drilled_shell()
        raw = _brep(before)
        for angle, lift in ((0., 2.), (22., 2.), (28., 0.)):
            with self.subTest(angle=angle, lift=lift):
                moved = move_native_through(before, (cross_wall(before),), (0., 0., lift), (0., 0., angle), ZERO,
                                            allow_rotation=True, curved=True)
                wanted, _ = cross_drilled_shell(angle=angle, lift=lift)
                self.assert_shape(moved, wanted)
        self.assertEqual(_brep(before), raw)

    def test_axial_violation_frame_rotation_and_seam_crossing_are_never_committed(self):
        before, _ = cross_drilled_shell()
        seam = -math.degrees(math.acos(.2))
        for translation, turn, pivot, message in (
                ((1., 0., 0.), ZERO, ZERO, 'round mouth axis'),
                (ZERO, (0., 0., 20.), (2., 0., 0.), 'round mouth axis'),
                ((0., 0., 12.), ZERO, ZERO, 'leaves its native mouth'),
                (ZERO, (0., 0., seam), ZERO, 'seam|outside')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                move_native_through(before, (cross_wall(before),), translation, turn, pivot,
                                    allow_rotation=True, curved=True)

    def test_saves_curved_move_mode_and_replays_its_angle_expression(self):
        before, _ = cross_drilled_shell()
        root = _frozen(before)
        graph = FeatureGraph([root], {'turn': '22 deg'})
        stock = graph.latest_solid
        index = stock.faces().index(cross_wall(stock))
        ref = make_reference(root.id, stock, 'face', index, graph.body_names[root.id], body_frame=True)
        args = {'target_faces': [{**ref, 'track_survivors': False}], MOVE_NATIVE_THROUGH: True,
                NATIVE_THROUGH_CURVED_MOVE: True, NATIVE_THROUGH_ROTATION: True,
                'translation': [0., 0., 2.], 'rotation': [0., 0., 'turn'], 'pivot': ZERO}
        step = Feature.create('Slide and turn cross passage', 'move_planar_faces', args, root.id)
        built = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'curved-move.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(file) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            m = json.loads(files['manifest.json'])
            self.assertEqual(m['version'], NATIVE_THROUGH_CURVED_MOVE_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id), step)
            loaded.set_parameters({'turn': '24 deg'})
            wanted, _ = cross_drilled_shell(angle=24., lift=2.)
            self.assert_shape(loaded.latest_solid.solids()[0], wanted)
            m['version'] -= 1
            files['manifest.json'] = json.dumps(m)
            with zipfile.ZipFile(file, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'curved native passage move archive'):
                load_snapshot(file)


class MoveCurvedThroughViewportTest(unittest.TestCase):
    setUp = viewport_fixture.BlindPocketHealViewportTest.setUp
    close_dialog = viewport_fixture.BlindPocketHealViewportTest.close_dialog
    close_owned = viewport_fixture.BlindPocketHealViewportTest.close_owned

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_curved_passage_opt_in_can_slide_then_reopen_and_undo(self):
        before, _ = cross_drilled_shell()
        root = _frozen(before)
        graph = FeatureGraph([root])
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        index = manager.current_part.faces().index(cross_wall(manager.current_part))
        manager.selected_face_ids = {index}
        manager.selected_face_id = index
        panel = owner.open_face_edit('move_planar_faces')
        self.addCleanup(self.close_owned, panel)
        panel.move_openings.setChecked(True)
        panel.move_native_through.setChecked(True)
        panel.motion['translation'][2].setValue(2.)
        self.assertFalse(panel.ok.isEnabled())
        panel.curved_native_move.setChecked(True)
        self.assertTrue(panel.ok.isEnabled(), panel.message.text())
        self.assertIs(manager.parametric_graph, graph)
        panel.ok.click()
        step = manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[NATIVE_THROUGH_CURVED_MOVE])
        editor = owner.edit_feature_settings(step)
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.curved_native_move.isChecked())
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
