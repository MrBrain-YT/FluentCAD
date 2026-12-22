"""Scoped native face partitions keep per-body volume and avoid foreign selection."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pyvista as pv
from PySide6 import QtWidgets

from UI.main.split_face_dialog import SplitFaceDialog
from UI.model.ActionManager import ActionManager
from UI.model.component_split_face_scope import (
    COMPONENT_SPLIT_FACE, COMPONENT_SPLIT_FACE_ARCHIVE, pack_component_split_face,
)
from UI.model.feature_graph import Feature, feature_dependencies
from UI.model.geometry_references import make_reference
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.split_face_groups import SPLIT_FACE_GROUPS
from test_component_split_scope import split_fixture
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def top_face(graph, index):
    solid = graph.latest_solid.solids()[index]
    top = max(solid.faces(), key=lambda face: face.center().Z)
    return next(i for i, face in enumerate(graph.latest_solid.faces()) if face.is_same(top))


def face_recipe(graph, names, index, tool):
    ref = make_reference(graph.latest_solid_id, graph.latest_solid, 'face', top_face(graph, index),
                         names, body_frame=True)
    return {'faces': [{'kind': 'face', 'reference': ref}], 'tools': [tool]}


def scoped_feature(graph, owner, names, recipe):
    return Feature.create('Owned Split Face', 'split_face',
        pack_component_split_face(graph, owner.id, owner.parameters['occurrence_id'],
                                  graph.latest_solid, graph.latest_solid_id, names, recipe), graph.latest_solid_id)


class ActiveComponentSplitFaceModelTest(TestCase):
    def test_exact_owned_datum_split_does_not_change_volume_or_foreign_topology(self):
        graph, owner, _, names, _, plane, _ = split_fixture()
        recipe = face_recipe(graph, names, 1, {'kind': 'plane', 'feature_id': plane.id})
        step = scoped_feature(graph, owner, names, recipe)
        result = graph.inserting(len(graph.features), [step])
        before, after = graph.latest_solid.solids(), result.latest_solid.solids()
        self.assertEqual(step.parameters[COMPONENT_SPLIT_FACE]['targets'], [names[1]])
        self.assertEqual(feature_dependencies(step), {graph.latest_solid_id, owner.id, plane.id})
        self.assertEqual(result.body_names[step.id], names)
        self.assertEqual(result.reviewed_touched[step.id], (names[1],))
        self.assertTrue(before[0].is_same(after[0]))
        self.assertTrue(before[2].is_same(after[2]))
        self.assertEqual(len(after[1].faces()), len(before[1].faces()) + 1)
        self.assertAlmostEqual(after[1].volume, before[1].volume)
        top_areas = sorted(round(face.area) for face in after[1].faces() if face.center().Z > 3.99)
        self.assertEqual(top_areas, [18, 30])

    def test_two_groups_remain_owned_and_exact_after_snapshot_reopen(self):
        graph, owner, _, names, _, plane, _ = split_fixture()
        groups = [face_recipe(graph, names, 1, {'kind': 'plane', 'feature_id': plane.id}),
                  face_recipe(graph, names, 2, {'kind': 'plane', 'origin': [7, 0, 0], 'normal': [1, 0, 0]})]
        step = scoped_feature(graph, owner, names, {SPLIT_FACE_GROUPS: groups})
        result = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as folder:
            path = Path(folder, 'owned-split-faces.fcad')
            save_snapshot(path, result.latest_solid, [], [], feature_graph=result)
            self.assertEqual(archive_version(path), COMPONENT_SPLIT_FACE_ARCHIVE)
            loaded = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(loaded.feature_step(step.id), step)
        self.assertEqual(loaded.body_names[step.id], names)
        self.assertEqual(loaded.reviewed_touched[step.id], names[1:3])
        self.assertEqual([len(body.faces()) for body in loaded.latest_solid.solids()], [6, 7, 7, 6])
        self.assertEqual([round(body.volume) for body in loaded.latest_solid.solids()], [8, 192, 144, 64])

    def test_foreign_tool_and_target_cannot_be_reviewed_and_saved_targets_are_checked(self):
        graph, owner, _, names, _, plane, foreign = split_fixture()
        for index, tool, expected in (
            (1, {'kind': 'plane', 'feature_id': foreign.id}, 'owned by the active component'),
            (0, {'kind': 'plane', 'feature_id': plane.id}, 'belong to the same component'),
            (1, {'kind': 'surface', 'feature_id': plane.id}, 'does not use a surface'),
        ):
            with self.subTest(error=expected), self.assertRaisesRegex(ValueError, expected):
                scoped_feature(graph, owner, names, face_recipe(graph, names, index, tool))
        step = scoped_feature(graph, owner, names, face_recipe(graph, names, 1, {'kind': 'plane', 'feature_id': plane.id}))
        wrong = replace(step, parameters={**step.parameters, COMPONENT_SPLIT_FACE: {
            **step.parameters[COMPONENT_SPLIT_FACE], 'targets': [names[2]],
        }})
        with self.assertRaisesRegex(ValueError, 'no longer match'):
            graph.inserting(len(graph.features), [wrong])

    def test_suppressed_owned_tool_blocks_without_modifying_other_component(self):
        graph, owner, _, names, _, plane, _ = split_fixture()
        step = scoped_feature(graph, owner, names, face_recipe(graph, names, 1, {'kind': 'plane', 'feature_id': plane.id}))
        result = graph.inserting(len(graph.features), [step])
        suppressed = result.with_suppression([plane.id], True)
        self.assertIn(step.id, suppressed.blocked)
        self.assertEqual(suppressed.latest_solid_id, graph.latest_solid_id)
        self.assertTrue(suppressed.latest_solid.solids()[0].is_same(graph.latest_solid.solids()[0]))


class ActiveComponentSplitFaceViewportTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_native_target_picker_rejects_foreign_faces_and_applies_one_owned_step(self):
        graph, _, _, names, scope, owned, foreign = split_fixture()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering = True
        manager = ActionManager(plotter)
        manager.install_parametric_graph(graph, reset_history=True)
        manager.active_component_occurrence = scope['occurrence']
        dialog = SplitFaceDialog(manager)
        self.addCleanup(dispose_viewport_test_widget, dialog)
        planes = [value for _, value in dialog.tool_options['plane']]
        self.assertIn({'kind': 'plane', 'feature_id': owned.id}, planes)
        self.assertNotIn({'kind': 'plane', 'feature_id': foreign.id}, planes)
        for index in (0, 1):
            with patch.object(manager, '_get_face_under_mouse', return_value=(top_face(graph, index), None)):
                dialog.scene_click()
            if index == 0:
                self.assertIn('active component', dialog.message.text())
                self.assertFalse(dialog.face_indices)
        dialog.selected_tools = [{'kind': 'plane', 'feature_id': owned.id}]
        dialog.pick_mode = None
        dialog.update_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertIs(manager.parametric_graph, graph)
        dialog.accept()
        result = dialog.candidate
        self.assertIsNotNone(result, dialog.message.text())
        self.assertEqual(result.reviewed_touched[result.latest_solid_id], (names[1],))
        manager.install_parametric_graph(result, component_new_body=True)
        manager.active_component_occurrence = None
        edit = SplitFaceDialog(manager, feature_id=result.latest_solid_id)
        self.addCleanup(dispose_viewport_test_widget, edit)
        self.assertIsNotNone(edit.result_shape, edit.message.text())
        self.assertEqual(edit.owned_indices, dialog.owned_indices)
        edit.reject()
        self.assertTrue(manager.undo_solid())
