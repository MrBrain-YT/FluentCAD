"""Move complete tapered and branching channels on their original cap planes."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepAdaptor import BRepAdaptor_Surface
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.move_native_through import MOVE_NATIVE_THROUGH, MOVE_NATIVE_THROUGH_ARCHIVE, move_native_through
from UI.model.snapshot import load_snapshot, save_snapshot
from test_heal_native_through import body_pair, through_faces, through_recipe
from test_round_face_modifications import _brep, _frozen
import test_zz_heal_blind_pockets as viewport_fixture


ZERO = [0., 0., 0.]


class MoveNativeThroughTest(unittest.TestCase):
    def test_tapered_and_branching_passages_translate_while_unrelated_blind_void_stays(self):
        for branching in (False, True):
            with self.subTest(branching=branching):
                body, _ = body_pair(branching)
                before = _brep(body)
                moved = move_native_through(body, through_faces(body), (2.6, 0., 0.), ZERO, ZERO)
                wanted, _ = body_pair(branching, 2.6)
                self.assertEqual(len(moved.faces()), len(wanted.faces()))
                self.assertAlmostEqual(moved.volume, body.volume, delta=1.e-8 * body.volume)
                common = cad.Compound(BRepAlgoAPI_Common(wanted.wrapped, moved.wrapped).Shape())
                self.assertAlmostEqual(common.volume, wanted.volume, delta=1.e-8 * wanted.volume)
                keep, = [f for f in moved.faces() if f.geom_type == cad.GeomType.CYLINDER and abs(f.radius - .85) < 1.e-7]
                self.assertAlmostEqual(BRepAdaptor_Surface(keep.wrapped).Cylinder().Location().X(), 6.)
                self.assertEqual(_brep(body), before)

    def test_planar_compatibility_and_wall_collision_fail_closed(self):
        body, _ = body_pair()
        wanted = through_faces(body)
        for move, rotation, message in (
                ((0., 1., 0.), ZERO, 'every original passage mouth plane'),
                ((2., 0., 0.), (0., 0., 12.), 'without rotation'),
                ((11., 0., 0.), ZERO, 'outside boundary'),
                ((6., 0., 0.), ZERO, 'unreviewed void|touch|intersect|overlap'),
                (ZERO, ZERO, 'nonzero translation')):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                move_native_through(body, wanted, move, rotation, ZERO)

    def test_expressions_and_exact_archive_replay_reviewed_walls(self):
        body, _ = body_pair()
        base = _frozen(body)
        graph = FeatureGraph([base], {'offset_x': '2 mm'})
        args = {'target_faces': through_recipe(graph, base)['target_faces'], MOVE_NATIVE_THROUGH: True,
                'translation': ['offset_x', 0., 0.], 'rotation': ZERO, 'pivot': ZERO}
        step = Feature.create('Translate passage', 'move_planar_faces', args, base.id)
        built = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'translated-passage.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(file) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            m = json.loads(files['manifest.json'])
            self.assertEqual(m['version'], MOVE_NATIVE_THROUGH_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id), step)
            self.assertAlmostEqual(loaded.latest_solid.volume, body.volume, delta=1.e-8 * body.volume)
            loaded.set_parameters({'offset_x': '2.45 mm'})
            revised, _ = body_pair(True, 2.45)
            actual = cad.Compound(BRepAlgoAPI_Common(revised.wrapped, loaded.latest_solid.solids()[0].wrapped).Shape())
            self.assertAlmostEqual(actual.volume, revised.volume, delta=1.e-8 * revised.volume)
            m['version'] -= 1
            files['manifest.json'] = json.dumps(m)
            with zipfile.ZipFile(file, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'through-passage Move Faces archive'):
                load_snapshot(file)


class MoveNativeThroughViewportTest(unittest.TestCase):
    setUp = viewport_fixture.BlindPocketHealViewportTest.setUp
    close_dialog = viewport_fixture.BlindPocketHealViewportTest.close_dialog
    close_owned = viewport_fixture.BlindPocketHealViewportTest.close_owned

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_actual_move_faces_uses_original_planes_and_reopens_option(self):
        body, _ = body_pair()
        base = _frozen(body)
        graph = FeatureGraph([base])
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
        dialog.motion['translation'][1].setValue(1.)
        self.assertFalse(dialog.ok.isEnabled())
        dialog.motion['translation'][1].setValue(0.)
        dialog.motion['translation'][0].setValue(2.)
        self.assertTrue(dialog.ok.isEnabled(), dialog.hint.text())
        self.assertIs(manager.parametric_graph, graph)
        dialog.ok.click()
        result = manager.parametric_graph.features[-1]
        self.assertTrue(result.parameters[MOVE_NATIVE_THROUGH])
        editor = owner.edit_feature_settings(result)
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.move_native_through.isChecked())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
