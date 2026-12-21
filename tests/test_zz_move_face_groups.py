"""Simultaneous Move Faces groups in the model, archive, and native scene dock."""
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

import build123d as cad
from PySide6 import QtWidgets
from shiboken6 import isValid

import test_fusion_fillet_flow as flow_fixture
from test_round_face_modifications import _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.geometry_references import make_reference
from UI.model.move_face_groups import (
    FaceMotion, MOVE_FACE_GROUPS, MOVE_FACE_GROUPS_VERSION, review_move_face_groups,
)
from UI.model.snapshot import load_snapshot, save_snapshot


def source_stock():
    return cad.Solid.make_box(20.,18.,12.)


def at_normal(shape, direction, upper_x=25.):
    return next(i for i, face in enumerate(shape.faces())
                if (face.normal_at()-cad.Vector(direction)).length < 1.e-6 and face.center().X < upper_x)


def side_groups(shape):
    right = at_normal(shape, (1.,0.,0.))
    top = at_normal(shape, (0.,0.,1.))
    return [
        FaceMotion((right,), (2.,0.,0.), (0.,0.,0.), (0.,0.,0.)),
        FaceMotion((top,), (0.,0.,-1.), (0.,0.,0.), (0.,0.,0.)),
    ]


def record(source, feature_id, names, motion):
    faces = [make_reference(feature_id, source, 'face', index, names, body_frame=True) for index in motion.indices]
    for ref in faces:
        ref['track_survivors'] = False
    return {'target_faces':faces, 'translation':list(motion.translation),
            'rotation':list(motion.rotation), 'pivot':list(motion.pivot)}


class MoveFacesGroupsTest(unittest.TestCase):
    def test_move_perpendicular_supports_simultaneously_and_retain_sibling(self):
        stock = source_stock()
        sibling = cad.Solid.make_sphere(2.).translate((40.,0.,0.))
        model = cad.Part([stock,sibling])
        motions = side_groups(model)
        body, affected = review_move_face_groups(model, motions)
        reordered, _ = review_move_face_groups(model, list(reversed(motions)))
        self.assertEqual(affected, (0,))
        self.assertAlmostEqual(body.solids()[0].volume, 22.*18.*11.)
        self.assertAlmostEqual(reordered.solids()[0].volume, body.solids()[0].volume)
        self.assertAlmostEqual(body.solids()[0].bounding_box().max.X, 22.)
        self.assertAlmostEqual(body.solids()[0].bounding_box().max.Z, 11.)
        self.assertTrue(body.solids()[1].is_same(sibling))

    def test_independent_rotation_and_translation_resolve_original_supports(self):
        model = cad.Part([source_stock()])
        right, top = side_groups(model)
        top = FaceMotion(top.indices, (0.,0.,0.), (0.,9.,0.), (10.,0.,12.))
        result, _ = review_move_face_groups(model, [right,top])
        slanted = next(f for f in result.faces() if f.normal_at().Z > .9)
        self.assertAlmostEqual(slanted.normal_at().get_angle(cad.Vector(0,0,1)), 9.)
        self.assertAlmostEqual(result.volume, 22.*18.*12.-22.*18.*math.tan(math.radians(9.)), places=6)

    def test_duplicate_noop_reverse_and_collapsing_supports_are_rejected(self):
        model = cad.Part([source_stock()])
        first, second = side_groups(model)
        for group, message in (
            (first, 'distinct solid faces'),
            (FaceMotion(second.indices, (0.,0.,0.), (0.,0.,0.), second.pivot), 'unchanged'),
            (FaceMotion(second.indices, (0.,0.,0.), (120.,0.,0.), second.pivot), 'reverse'),
            (FaceMotion(second.indices, (0.,0.,-20.), (0.,0.,0.), second.pivot), 'enclose a solid'),
        ):
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                review_move_face_groups(model, [first,group])
        self.assertAlmostEqual(model.volume, 4320.)

    def test_parameter_replay_and_snapshot_require_pinned_body_frame(self):
        root = _frozen(source_stock())
        base = FeatureGraph([root], {'walltravel':'2 mm'})
        names = base.body_names[root.id]
        rows = [record(base.latest_solid, root.id, names, job) for job in side_groups(base.latest_solid)]
        rows[0]['translation'][0] = 'walltravel'
        step = Feature.create('Move selected supports', 'move_planar_faces', {MOVE_FACE_GROUPS:rows}, root.id)
        built = base.inserting(1, [step])
        self.assertEqual(built.body_names[step.id], names)
        self.assertEqual(built.reviewed_touched[step.id], names)
        built.set_parameters({'walltravel':'4 mm'})
        self.assertAlmostEqual(built.latest_solid.volume, 24.*18.*11.)
        with TemporaryDirectory() as work:
            path = Path(work)/'Move groups.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(path) as archive:
                files = {name:archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], MOVE_FACE_GROUPS_VERSION)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(restored.body_names[step.id], names)
            self.assertAlmostEqual(restored.latest_solid.volume, 24.*18.*11.)
            manifest['version'] -= 1
            files['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(path, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'grouped Move Faces archive'):
                load_snapshot(path, include_feature_graph=True)


class MoveFacesGroupsViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        flow_fixture.FusionModifyFlowTest.setUp(self)

    def close_dialog(self):
        flow_fixture.FusionModifyFlowTest.close_dialog(self)

    def close_owned(self, dialog):
        if dialog is not None and isValid(dialog) and self.owner.active_operation_dialog is dialog:
            dialog.reject()
        dispose_viewport_test_widget(dialog)

    def test_independent_entries_switch_restore_commit_cancel_edit_and_undo(self):
        root = _frozen(source_stock())
        graph = FeatureGraph([root], {'walltravel':'2 mm'})
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        shape = manager.current_part
        dialog = owner.open_face_edit('move_planar_faces')
        self.addCleanup(self.close_owned, dialog)
        first, second = side_groups(shape)
        with patch.object(manager, '_get_face_under_mouse', return_value=(first.indices[0], None)):
            dialog.scene_click()
        self.assertTrue(dialog.motion['translation'][0].apply_input('walltravel'))
        dialog.refresh()
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        dialog.set_list.add_button.click()
        self.assertFalse(dialog.ok.isEnabled())
        self.assertFalse(dialog.move_openings.isChecked())
        with patch.object(manager, '_get_face_under_mouse', return_value=(second.indices[0], None)):
            dialog.scene_click()
        dialog.motion['translation'][2].setValue(-1.)
        self.assertTrue(dialog.ok.isEnabled(), dialog.message.text())
        dialog.set_list.table.setCurrentItem(dialog.set_list.table.topLevelItem(0))
        self.assertEqual(dialog.motion['translation'][0].stored_expression(), 'walltravel')
        self.assertAlmostEqual(dialog.result_shape.volume, 22.*18.*11.)
        self.assertIs(manager.current_part, shape)
        dialog.ok.click()
        step = manager.parametric_graph.features[-1]
        self.assertIn(MOVE_FACE_GROUPS, step.parameters)
        editor = owner.open_face_edit('move_planar_faces', editing=step)
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.ok.isEnabled(), editor.message.text())
        self.assertEqual(editor.set_list.table.topLevelItemCount(), 2)
        editor.set_list.table.setCurrentItem(editor.set_list.table.topLevelItem(1))
        self.assertAlmostEqual(editor.motion['translation'][2].value(), -1.)
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
