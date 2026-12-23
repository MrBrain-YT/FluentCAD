"""Reviewed native through-passage healing preserves unselected material."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from PySide6 import QtWidgets

from UI.model.face_edit_feature import HEAL_THROUGH_OPENINGS
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.heal_native_through import HEAL_NATIVE_THROUGH, HEAL_NATIVE_THROUGH_ARCHIVE, heal_native_through_passages
from UI.model.snapshot import load_snapshot, save_snapshot
from test_round_face_modifications import _brep, _frozen
import test_zz_heal_blind_pockets as viewport_fixture


def body_pair(branch=True, position=0., offset_y=0.):
    box = cad.Solid.make_box(24., 20., 12., cad.Plane(origin=(-12., -10., 0.)))
    keep = cad.Solid.make_cylinder(.85, 6., cad.Plane(origin=(6., 0., 7.)))
    exact = box.cut(keep)
    main = cad.Solid.make_cylinder(1.6, 14., cad.Plane(origin=(0., 0., -1.)))
    shoulder = cad.Solid.make_cone(1.6, 2.8, 6., cad.Plane(origin=(0., 0., 8.)))
    cutters = [main, shoulder]
    if branch:
        cutters.append(cad.Solid.make_cylinder(.9, 12., cad.Plane(origin=(0., 0., 5.), z_dir=(0., 1., 0.))))
    return exact.cut(*(tool.translate((position, offset_y, 0.)) for tool in cutters)), exact


def through_faces(body):
    return tuple(face for face in body.faces()
                 if face.geom_type in (cad.GeomType.CYLINDER, cad.GeomType.CONE) and abs(face.center().X) < 3.)


def through_recipe(graph, base):
    part = graph.latest_solid
    selected = through_faces(part)
    names = graph.body_names[base.id]
    indices = [i for i, face in enumerate(part.faces()) if any(face.is_same(pick) for pick in selected)]
    return {'target_faces': [{**make_reference(base.id, part, 'face', i, names, body_frame=True),
                              'track_survivors': False} for i in indices],
            HEAL_THROUGH_OPENINGS: True, HEAL_NATIVE_THROUGH: True}


class NativeThroughHealTest(unittest.TestCase):
    def test_tapered_and_branching_passages_are_filled_exactly_over_a_retained_blind_hole(self):
        for branching in (False, True):
            with self.subTest(branching=branching):
                body, expected = body_pair(branching)
                before = _brep(body)
                selected = through_faces(body)
                self.assertEqual(len(selected), 3 if branching else 2)
                healed = heal_native_through_passages(body, selected)
                self.assertTrue(healed.is_valid)
                self.assertEqual(len(healed.faces()), len(expected.faces()))
                self.assertAlmostEqual(healed.volume, expected.volume, places=6)
                common = cad.Compound(BRepAlgoAPI_Common(healed.wrapped, expected.wrapped).Shape())
                self.assertAlmostEqual(common.volume, expected.volume, places=6)
                untouched, = [f for f in healed.faces() if f.geom_type == cad.GeomType.CYLINDER]
                self.assertAlmostEqual(untouched.radius, .85)
                self.assertEqual(_brep(body), before)

    def test_unselected_branch_wall_and_unrelated_floor_fail_instead_of_filling_extra_material(self):
        body, _ = body_pair()
        wanted = through_faces(body)
        for incomplete in ((wanted[0],), (*wanted, *[f for f in body.faces() if f.geom_type == cad.GeomType.CYLINDER
                                                      and f.center().X > 3.])):
            with self.assertRaises(ValueError):
                heal_native_through_passages(body, incomplete)

    def test_archive_replay_body_scope_and_holes_on_other_stock(self):
        body, expected = body_pair()
        neighbor = cad.Solid.make_box(3., 4., 5., cad.Plane(origin=(40., 0., 0.)))
        base = _frozen(body, neighbor)
        graph = FeatureGraph([base])
        recipe = through_recipe(graph, base)
        step = Feature.create('Close reviewed passage', 'delete_face_heal', recipe, base.id)
        built = graph.inserting(len(graph.features), [step])
        self.assertIn(step.id, built.results, built.blocked)
        self.assertTrue(built.latest_solid.solids()[-1].is_same(graph.latest_solid.solids()[-1]))
        self.assertAlmostEqual(built.latest_solid.volume, expected.volume + neighbor.volume, places=6)
        with TemporaryDirectory() as loc:
            file = Path(loc, 'through-native.fcad')
            save_snapshot(file, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(file) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            m = json.loads(files['manifest.json'])
            self.assertEqual(m['version'], HEAL_NATIVE_THROUGH_ARCHIVE)
            loaded = load_snapshot(file, include_feature_graph=True)[-1]
            self.assertEqual(loaded.feature_step(step.id), step)
            self.assertAlmostEqual(loaded.latest_solid.volume, built.latest_solid.volume)
            m['version'] -= 1
            files['manifest.json'] = json.dumps(m)
            with zipfile.ZipFile(file, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'through-passage Heal archive'):
                load_snapshot(file)


class NativeThroughHealViewportTest(unittest.TestCase):
    setUp = viewport_fixture.BlindPocketHealViewportTest.setUp
    close_dialog = viewport_fixture.BlindPocketHealViewportTest.close_dialog
    close_owned = viewport_fixture.BlindPocketHealViewportTest.close_owned

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_delete_face_review_opt_in_previews_and_reopens_native_passage(self):
        body, expected = body_pair()
        base = _frozen(body)
        graph = FeatureGraph([base])
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        desired = through_faces(manager.current_part)
        indices = {i for i, face in enumerate(manager.current_part.faces()) if any(face.is_same(p) for p in desired)}
        manager.selected_face_ids = indices
        manager.selected_face_id = min(indices)
        owner.command_actions['delete_face_heal'].trigger()
        dialog = owner.active_operation_dialog
        self.addCleanup(self.close_owned, dialog)
        self.assertTrue(dialog.property('anchorUnderCube'))
        self.assertTrue(dialog.heal_native_through.isHidden())
        dialog.heal_openings.setChecked(True)
        self.assertFalse(dialog.heal_native_through.isHidden())
        self.assertFalse(dialog.ok.isEnabled())
        dialog.heal_native_through.setChecked(True)
        self.assertTrue(dialog.ok.isEnabled(), dialog.hint.text())
        self.assertIs(manager.parametric_graph, graph)
        dialog.ok.click()
        result = manager.parametric_graph.features[-1]
        self.assertTrue(result.parameters[HEAL_NATIVE_THROUGH])
        self.assertAlmostEqual(manager.parametric_graph.latest_solid.volume, expected.volume, places=6)
        editor = owner.edit_feature_settings(result)
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.heal_openings.isChecked())
        self.assertTrue(editor.heal_native_through.isChecked())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
