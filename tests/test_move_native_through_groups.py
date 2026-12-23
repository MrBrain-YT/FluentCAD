"""Simultaneous native passage moves, including swaps of dissimilar channels."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from PySide6 import QtWidgets

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.move_face_groups import MOVE_FACE_GROUPS
from UI.model.move_native_through import MOVE_NATIVE_THROUGH_GROUPS, MOVE_NATIVE_THROUGH_GROUPS_ARCHIVE, move_native_through_groups
from UI.model.snapshot import load_snapshot, save_snapshot
import test_zz_heal_blind_pockets as viewport_fixture
from test_round_face_modifications import _brep, _frozen


ZERO = [0., 0., 0.]


def stock(left=-6., right=6.):
    blank = cad.Solid.make_box(28., 20., 12., cad.Plane(origin=(-14., -10., 0.)))
    first = (
        cad.Solid.make_cylinder(1.6, 14., cad.Plane(origin=(left, 0., -1.))),
        cad.Solid.make_cone(1.6, 2.8, 6., cad.Plane(origin=(left, 0., 8.))),
        cad.Solid.make_cylinder(.9, 12., cad.Plane(origin=(left, 0., 5.), z_dir=(0., 1., 0.))),
    )
    second = (
        cad.Solid.make_cylinder(1.1, 14., cad.Plane(origin=(right, 0., -1.))),
        cad.Solid.make_cone(1.1, 2., 6., cad.Plane(origin=(right, 0., 8.))),
    )
    return blank.cut(*first, *second)


def passage_faces(body, left):
    return tuple(face for face in body.faces()
                 if face.geom_type in (cad.GeomType.CYLINDER, cad.GeomType.CONE) and (face.center().X < 0.) == left)


def native_groups(graph, root, moves):
    part = graph.latest_solid
    names = graph.body_names[root.id]
    rows = []
    for left, move in zip((True, False), moves, strict=True):
        faces = passage_faces(part, left)
        refs = [{**make_reference(root.id, part, 'face', i, names, body_frame=True), 'track_survivors': False}
                for i, face in enumerate(part.faces()) if any(face.is_same(p) for p in faces)]
        rows.append({'target_faces': refs, 'translation': [move, 0., 0.], 'rotation': ZERO, 'pivot': ZERO})
    return {MOVE_FACE_GROUPS: rows, MOVE_NATIVE_THROUGH_GROUPS: True}


class MoveNativeGroupTest(unittest.TestCase):
    def assert_shape(self, result, witness):
        self.assertTrue(result.is_valid)
        self.assertEqual(len(result.faces()), len(witness.faces()))
        common = cad.Compound(BRepAlgoAPI_Common(result.wrapped, witness.wrapped).Shape())
        self.assertAlmostEqual(result.volume, witness.volume, delta=witness.volume * 1.e-8)
        self.assertAlmostEqual(common.volume, witness.volume, delta=witness.volume * 1.e-8)

    def test_branch_and_taper_swap_exactly_and_reversing_author_order_keeps_shape(self):
        body = stock()
        before = _brep(body)
        jobs = [(passage_faces(body, True), (12., 0., 0.), ZERO, ZERO),
                (passage_faces(body, False), (-12., 0., 0.), ZERO, ZERO)]
        witness = stock(6., -6.)
        for tasks in (jobs, list(reversed(jobs))):
            self.assert_shape(move_native_through_groups(body, tasks), witness)
        self.assertEqual(_brep(body), before)

    def test_collision_and_dividing_one_passage_between_groups_do_not_apply(self):
        body = stock()
        left, right = passage_faces(body, True), passage_faces(body, False)
        for jobs, message in (
            ([(left, (7., 0., 0.), ZERO, ZERO), (right, (-5., 0., 0.), ZERO, ZERO)], 'touch|overlap|intersect'),
            ([(left[:-1], (12., 0., 0.), ZERO, ZERO), ((left[-1], *right), (-12., 0., 0.), ZERO, ZERO)],
             'every wall'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                move_native_through_groups(body, jobs)

    def test_group_recipe_reopens_and_recalculates_both_authored_motions(self):
        root = _frozen(stock())
        graph = FeatureGraph([root], {'exchange': '12 mm'})
        step = Feature.create('Swap actual native passages', 'move_planar_faces',
                              native_groups(graph, root, ('exchange', '-exchange')), root.id)
        built = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as loc:
            file = Path(loc, 'swap-passages.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(file) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            m = json.loads(files['manifest.json'])
            self.assertEqual(m['version'], MOVE_NATIVE_THROUGH_GROUPS_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id), step)
            self.assert_shape(loaded.latest_solid.solids()[0], stock(6., -6.))
            loaded.set_parameters({'exchange': '11 mm'})
            self.assert_shape(loaded.latest_solid.solids()[0], stock(5., -5.))
            m['version'] -= 1
            files['manifest.json'] = json.dumps(m)
            with zipfile.ZipFile(file, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'native passage group translation archive'):
                load_snapshot(file)


class MoveNativeGroupViewportTest(unittest.TestCase):
    setUp = viewport_fixture.BlindPocketHealViewportTest.setUp
    close_dialog = viewport_fixture.BlindPocketHealViewportTest.close_dialog
    close_owned = viewport_fixture.BlindPocketHealViewportTest.close_owned

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_group_control_recovers_valid_final_layout_and_undoes_one_operation(self):
        root = _frozen(stock())
        graph = FeatureGraph([root])
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        part = manager.current_part
        groups = [passage_faces(part, left) for left in (True, False)]
        picks = [[i for i, f in enumerate(part.faces()) if any(f.is_same(pick) for pick in group)] for group in groups]
        manager.selected_face_ids = set(picks[0])
        manager.selected_face_id = min(picks[0])
        dialog = owner.open_face_edit('move_planar_faces')
        self.addCleanup(self.close_owned, dialog)
        dialog.move_openings.setChecked(True)
        dialog.move_native_through.setChecked(True)
        dialog.motion['translation'][0].setValue(12.)
        self.assertFalse(dialog.ok.isEnabled())
        dialog.set_list.add_button.click()
        for index in picks[1]:
            with patch.object(manager, '_get_face_under_mouse', return_value=(index, None)):
                dialog.scene_click()
        dialog.motion['translation'][0].setValue(-12.)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        self.assertIs(manager.parametric_graph, graph)
        dialog.ok.click()
        step = manager.parametric_graph.features[-1]
        self.assertTrue(step.parameters[MOVE_NATIVE_THROUGH_GROUPS])
        editor = owner.edit_feature_settings(step)
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.move_native_through.isChecked())
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
