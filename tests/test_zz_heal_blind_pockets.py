"""Native blind void healing preserves neighboring openings and material."""

import math
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

import build123d as cad
from PySide6 import QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _brep, _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget

from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.geometry_references import make_reference
from UI.model.heal_blind_pockets import (
    HEAL_BLIND_POCKETS, HEAL_BLIND_POCKETS_VERSION, heal_blind_pockets, review_blind_pockets,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def block_with_holes():
    stock = cad.Solid.make_box(36., 24., 12.)
    first = cad.Solid.make_cylinder(3., 9., cad.Plane(origin=(8., 8., 5.)))
    second = cad.Solid.make_cylinder(2., 6., cad.Plane(origin=(22., 14., 7.)))
    through = cad.Solid.make_cylinder(2., 18., cad.Plane(origin=(29., 6., -3.)))
    return stock.cut(first, second, through), stock, through


def first_pocket(body):
    return tuple(face for face in body.faces() if
        (face.geom_type == cad.GeomType.CYLINDER and abs(face.radius - 3.) < 1.e-7)
        or (face.geom_type == cad.GeomType.PLANE and abs(face.center().Z - 5.) < 1.e-7))


class BlindPocketHealTest(unittest.TestCase):
    def test_fill_one_and_leave_neighbor_blind_and_through_holes(self):
        body, _, _ = block_with_holes()
        before = _brep(body)
        picked = first_pocket(body)
        self.assertEqual(len(picked), 2)
        healed = heal_blind_pockets(body, picked)
        self.assertTrue(healed.is_valid)
        self.assertAlmostEqual(healed.volume-body.volume, math.pi*3.**2*7., places=6)
        self.assertEqual(len(healed.faces()), len(body.faces())-2)
        self.assertEqual(sorted(round(f.radius, 4) for f in healed.faces() if f.geom_type == cad.GeomType.CYLINDER), [2., 2.])
        self.assertEqual(_brep(body), before)

    def test_multiple_pockets_on_one_cap_leave_the_through_opening(self):
        body, stock, through = block_with_holes()
        selected = tuple(f for f in body.faces() if f.geom_type == cad.GeomType.PLANE
                         and any(abs(f.center().Z-z) < 1.e-7 for z in (5., 7.)))
        walls = tuple(f for f in body.faces() if f.geom_type == cad.GeomType.CYLINDER
                      and f.bounding_box().min.Z > 1.)
        _, pockets, _ = review_blind_pockets(body, (*selected, *walls))
        self.assertEqual(len(pockets), 2)
        self.assertEqual(len({pocket.mouth for pocket in pockets}), 1)
        healed = heal_blind_pockets(body, (*selected, *walls))
        self.assertAlmostEqual(healed.volume, stock.cut(through).volume, places=6)
        cap = max((f for f in healed.faces() if f.geom_type == cad.GeomType.PLANE), key=lambda f:f.center().Z)
        self.assertEqual(len(cap.inner_wires()), 1)

    def test_partial_cavity_through_hole_and_outer_wall_fail_closed(self):
        body, _, _ = block_with_holes()
        before = _brep(body)
        wall, = (f for f in first_pocket(body) if f.geom_type == cad.GeomType.CYLINDER)
        through, = (f for f in body.faces() if f.geom_type == cad.GeomType.CYLINDER and f.bounding_box().min.Z < 1.)
        exterior, = (f for f in body.faces() if f.geom_type == cad.GeomType.PLANE and f.center().X < .1)
        for selected in ([wall], [through], [exterior], [wall, wall]):
            with self.subTest(count=len(selected), kind=selected[0].geom_type):
                with self.assertRaises(ValueError):
                    heal_blind_pockets(body, selected)
        self.assertEqual(_brep(body), before)

    def test_countersunk_blind_pocket_with_cylindrical_wall_is_one_exact_review(self):
        top = 14.
        stock = cad.Solid.make_box(28., 24., top)
        neck = cad.Solid.make_cylinder(2., 6., cad.Plane(origin=(12., 11., 6.)))
        sink = cad.Solid.make_cone(2., 4., 2., cad.Plane(origin=(12., 11., 12.)))
        body = stock.cut(neck.fuse(sink))
        chosen = [f for f in body.faces() if f.geom_type in (cad.GeomType.CONE, cad.GeomType.CYLINDER)
                  or abs(f.center().Z - 6.) < 1.e-7]
        self.assertEqual(len(chosen), 3)
        healed = heal_blind_pockets(body, chosen)
        self.assertEqual(len(healed.faces()), 6)
        self.assertAlmostEqual(healed.volume, stock.volume, places=6)

    def test_graph_snapshot_keeps_original_body_identity_and_pinned_selection(self):
        body, _, _ = block_with_holes()
        feature = _frozen(body, cad.Solid.make_box(2., 2., 2., cad.Plane(origin=(45., 2., 1.))))
        graph = FeatureGraph([feature])
        stock = graph.latest_solid
        names = graph.body_names[feature.id]
        chosen = first_pocket(stock.solids()[0])
        refs = []
        for i, face in enumerate(stock.faces()):
            if any(face.is_same(target) for target in chosen):
                ref = make_reference(feature.id, stock, 'face', i, names, body_frame=True)
                ref['track_survivors'] = False
                refs.append(ref)
        self.assertEqual(len(refs), 2)
        absent = Feature.create('Partial pocket', 'delete_face_heal', {
            'target_faces': refs[:1], HEAL_BLIND_POCKETS: True}, feature.id)
        with self.assertRaisesRegex(RebuildError, 'complete planar mouth'):
            graph.inserting(1, [absent])
        floating = Feature.create('Unpinned selection', 'delete_face_heal', {
            'target_faces': [dict(ref, track_survivors=True) for ref in refs], HEAL_BLIND_POCKETS: True}, feature.id)
        with self.assertRaisesRegex(RebuildError, 'pinned'):
            graph.inserting(1, [floating])
        step = Feature.create('Close pocket', 'delete_face_heal', {
            'target_faces': refs, HEAL_BLIND_POCKETS: True}, feature.id)
        healed = graph.inserting(1, [step])
        self.assertEqual(healed.body_names[step.id], names)
        self.assertTrue(healed.latest_solid.solids()[1].is_same(stock.solids()[1]))
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'Healed pocket.fcad'
            save_snapshot(path, healed.latest_solid, [], [], feature_graph=healed)
            with zipfile.ZipFile(path) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], HEAL_BLIND_POCKETS_VERSION)
            rebuilt = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(rebuilt.body_names[step.id], names)
            self.assertAlmostEqual(rebuilt.latest_solid.volume, healed.latest_solid.volume, places=6)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(path, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'blind-pocket healing'):
                load_snapshot(path, include_feature_graph=True)


class BlindPocketHealViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_owned(self, dialog):
        if isValid(dialog) and self.owner.active_operation_dialog is dialog:
            dialog.reject()
        dispose_viewport_test_widget(dialog)

    def test_blind_mode_is_exclusive_cancel_safe_and_commits_one_undo(self):
        body, _, _ = block_with_holes()
        stock = _frozen(body)
        graph = FeatureGraph([stock])
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        original = manager.current_part
        wanted = first_pocket(original.solids()[0])
        target_ids = {i for i, face in enumerate(original.faces()) if any(face.is_same(f) for f in wanted)}

        def open_dialog():
            manager.selected_face_ids = set(target_ids)
            manager.selected_face_id = min(target_ids)
            owner.command_actions['delete_face_heal'].trigger()
            dialog = owner.active_operation_dialog
            self.addCleanup(self.close_owned, dialog)
            self.assertTrue(dialog.property('anchorUnderCube'))
            dialog.heal_openings.setChecked(True)
            dialog.heal_blind.setChecked(True)
            self.assertFalse(dialog.heal_openings.isChecked())
            self.assertFalse(dialog.heal_partitions.isChecked())
            self.assertTrue(dialog.ok.isEnabled(), dialog.hint.text())
            self.assertIs(manager.current_part, original)
            return dialog

        dialog = open_dialog()
        dialog.reject()
        self.assertIs(manager.parametric_graph, graph)
        self.assertFalse(manager.graph_undo)
        dialog = open_dialog()
        dialog.ok.click()
        created = manager.parametric_graph.features[-1]
        self.assertTrue(created.parameters[HEAL_BLIND_POCKETS])
        self.assertEqual(len(manager.graph_undo), 1)
        editor = owner.edit_feature_settings(created)
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.heal_blind.isChecked())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
