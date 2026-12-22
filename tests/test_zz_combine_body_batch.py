"""Shared-tool Boolean review across separate named target bodies."""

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
from test_round_face_modifications import _brep, _frozen
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.main.combine_dialog import CombineDialog
from UI.model.combine_body_batch import (
    COMBINE_BODY_BATCH, COMBINE_BODY_BATCH_VERSION, pack_combine_batch, prepare_combine_batch,
)
from UI.model.combine_body_groups import (
    COMBINE_BODY_GROUPS, COMBINE_BODY_GROUPS_VERSION, review_combine_groups,
)
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


def batch_stock():
    first = cad.Solid.make_box(20., 16., 5., cad.Plane(origin=(-10., -8., 0.)))
    second = cad.Solid.make_box(16., 12., 3., cad.Plane(origin=(-8., -6., 12.)))
    cutter = cad.Solid.make_cylinder(2., 19., cad.Plane(origin=(0., 0., -2.)))
    unrelated = cad.Solid.make_box(3., 3., 3., cad.Plane(origin=(30., 0., 0.)))
    return first, second, cutter, unrelated


class SharedCombineModelTest(unittest.TestCase):
    def setUp(self):
        self.stock = cad.Part(batch_stock())
        self.names = ('plate A', 'plate B', 'axial tool', 'untouched')

    def test_one_tool_cuts_both_targets_without_renaming_or_eating_neighbors(self):
        before = _brep(self.stock)
        result = prepare_combine_batch(self.stock, self.names, [1, 0], [2], 'cut', False)
        self.assertEqual(result.body_names, ('plate A', 'plate B', 'untouched'))
        self.assertEqual(result.touched, ('plate A', 'plate B', 'axial tool'))
        self.assertEqual(len(result.shape.solids()), 3)
        self.assertTrue(result.shape.solids()[-1].is_same(self.stock.solids()[-1]))
        self.assertAlmostEqual(result.entries[0].overlap_volume, 20.*math.pi, places=6)
        self.assertAlmostEqual(result.entries[1].overlap_volume, 12.*math.pi, places=6)
        retained = prepare_combine_batch(self.stock, self.names, [0, 1], [2], 'cut', True)
        self.assertEqual(retained.body_names, self.names)
        self.assertTrue(retained.shape.solids()[2].is_same(self.stock.solids()[2]))
        self.assertEqual(_brep(self.stock), before)

    def test_intersect_returns_one_independent_piece_per_target(self):
        result = prepare_combine_batch(self.stock, self.names, [0, 1], [2], 'intersect', True)
        for i, height in enumerate((5., 3.)):
            self.assertAlmostEqual(result.shape.solids()[i].volume, math.pi*4.*height, places=7)
            self.assertEqual(result.entries[i].index, i)
        self.assertEqual(result.touched, ('plate A', 'plate B'))

    def test_failure_does_not_consume_tools_or_commit_a_partial_batch(self):
        before = _brep(self.stock)
        cases = (([0, 3], [2], 'cut', 'do not intersect'), ([0, 1], [2, 3], 'cut', 'Each shared tool'),
                 ([0, 1], [1], 'cut', 'distinct tool bodies'), ([0, 1], [2], 'join', 'only Cut or Intersect'))
        for targets, tools, op, error in cases:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                prepare_combine_batch(self.stock, self.names, targets, tools, op, False)
        self.assertEqual(_brep(self.stock), before)

    def test_graph_archive_has_specific_version_and_retained_identities(self):
        source = _frozen(*batch_stock())
        graph = FeatureGraph([source])
        names = graph.body_names[source.id]
        args = pack_combine_batch(graph.latest_solid, names, [0, 1], [2], 'cut', False)
        step = Feature.create('Cut separate plates', 'combine', args, source.id)
        built = graph.inserting(1, [step])
        self.assertEqual(built.body_names[step.id], (names[0], names[1], names[3]))
        self.assertEqual(built.reviewed_touched[step.id], names[:3])
        with TemporaryDirectory() as work:
            path = Path(work) / 'Shared Combine.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(path) as archive:
                entries = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], COMBINE_BODY_BATCH_VERSION)
            rebuilt = load_snapshot(path, include_feature_graph=True)[-1]
            self.assertEqual(rebuilt.body_names[step.id], built.body_names[step.id])
            self.assertIn(COMBINE_BODY_BATCH, rebuilt.features[-1].parameters)
            manifest['version'] -= 1
            entries['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(path, 'w') as archive:
                for name, value in entries.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'shared-tool Combine'):
                load_snapshot(path, include_feature_graph=True)


def grouped_stock():
    first, second, cutter, unrelated = batch_stock()
    appendage = cad.Solid.make_box(3., 2., 1., cad.Plane(origin=(8., -1., 13.)))
    return first, second, cutter, appendage, unrelated


def grouped_recipes(names):
    return [{'target':names[0], 'tools':[names[2]], 'operation':'cut', 'keep_tools':True},
            {'target':names[1], 'tools':[names[3]], 'operation':'join', 'keep_tools':False}]


class MixedCombineGroupTest(unittest.TestCase):
    def test_exact_mixed_cut_join_and_unselected_identity(self):
        bodies = grouped_stock()
        source = cad.Part(bodies)
        names = ('first','second','cutter','extension','unrelated')
        before = _brep(source)
        result = review_combine_groups(source, names, grouped_recipes(names))
        self.assertEqual(result.touched, ('first','second','extension'))
        self.assertEqual(result.body_names, ('first','second','cutter','unrelated'))
        self.assertTrue(result.shape.solids()[-1].is_same(source.solids()[-1]))
        self.assertTrue(result.shape.solids()[-2].is_same(source.solids()[2]))
        self.assertAlmostEqual(result.shape.solids()[0].volume, bodies[0].volume - 20.*math.pi, places=6)
        self.assertAlmostEqual(result.shape.solids()[1].volume, bodies[1].volume + 6., places=6)
        self.assertEqual(_brep(source), before)

    def test_shared_tool_is_only_allowed_with_unconsumed_cut_or_intersect(self):
        source = cad.Part(grouped_stock())
        names = ('first','second','cutter','extension','unrelated')
        common = grouped_recipes(names)[0]
        good = [common, dict(common, target='second', operation='intersect')]
        result = review_combine_groups(source, names, good)
        self.assertAlmostEqual(result.shape.solids()[1].volume, 12.*math.pi, places=6)
        for variant in (dict(good[1], keep_tools=False), dict(good[1], operation='join')):
            with self.assertRaisesRegex(ValueError, 'Reuse a tool only'):
                review_combine_groups(source, names, [common, variant])
        with self.assertRaisesRegex(ValueError, 'cannot be both'):
            review_combine_groups(source, names, [common, dict(good[1], tools=['first'])])
        with self.assertRaisesRegex(ValueError, 'only one Combine group'):
            review_combine_groups(source, names, [common, common])

    def test_snapshot_retains_mixed_group_result_and_rejects_older_header(self):
        root = _frozen(*grouped_stock())
        graph = FeatureGraph([root])
        params = {COMBINE_BODY_GROUPS: grouped_recipes(graph.body_names[root.id])}
        step = Feature.create('Booleans', 'combine', params, root.id)
        built = graph.inserting(1, [step])
        names = built.body_names[step.id]
        with TemporaryDirectory() as work:
            path = Path(work) / 'Combine groups.fcad'
            save_snapshot(path, built.latest_solid, [], [], feature_graph=built)
            with zipfile.ZipFile(path) as archive:
                entries = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(entries['manifest.json'])
            self.assertEqual(manifest['version'], COMBINE_BODY_GROUPS_VERSION)
            self.assertEqual(load_snapshot(path, include_feature_graph=True)[-1].body_names[step.id], names)
            manifest['version'] -= 1
            entries['manifest.json'] = json.dumps(manifest)
            with zipfile.ZipFile(path, 'w') as archive:
                for name, value in entries.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'grouped Combine archive'):
                load_snapshot(path, include_feature_graph=True)


class SharedCombineViewportTest(unittest.TestCase):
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

    def test_clear_each_combine_field_and_toggle_result_keep_reviewed_scope(self):
        source=_frozen(*batch_stock())
        graph=FeatureGraph([source])
        owner,manager=self.owner,self.owner.action_manager
        manager.install_parametric_graph(graph,reset_history=True)
        shape=manager.current_part
        picker_ids=[next(i for i,face in enumerate(shape.faces())
                         if any(face.is_same(f) for f in body.faces())) for body in shape.solids()]
        owner.command_actions['combine'].trigger()
        dialog=owner.active_operation_dialog
        self.addCleanup(self.close_owned,dialog)
        ok=dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)

        def pick(kind,index):
            if dialog.pick_mode!=kind:
                dialog.pick(kind)
            with patch.object(manager,'_get_face_under_mouse',return_value=(picker_ids[index],None)):
                dialog.scene_click()

        dialog.batch.setChecked(True)
        pick('target',0)
        pick('target',1)
        pick('tools',2)
        self.assertTrue(ok.isEnabled(),dialog.message.text())
        self.assertEqual(dialog.review_rows.count(),2)
        self.assertTrue(dialog.target_input.clear_button.isEnabled())
        self.assertTrue(dialog.tools_input.clear_button.isEnabled())
        dialog.target_input.clear_button.click()
        self.assertEqual(dialog.batch_targets,set())
        self.assertEqual(dialog.tools,{2})
        self.assertFalse(ok.isEnabled())
        self.assertFalse(dialog.target_input.clear_button.isEnabled())
        self.assertTrue(dialog.tools_input.clear_button.isEnabled())
        self.assertNotIn('extrude_preview',manager.plotter.actors)
        pick('target',0)
        pick('target',1)
        dialog.pick('target')  # finish batch selecting, keep the tool
        self.assertTrue(ok.isEnabled(),dialog.message.text())
        dialog.tools_input.clear_button.click()
        self.assertEqual(dialog.batch_targets,{0,1})
        self.assertEqual(dialog.tools,set())
        self.assertFalse(ok.isEnabled())
        pick('tools',2)
        self.assertTrue(ok.isEnabled(),dialog.message.text())
        reviewed=dialog.result_shape.volume
        dialog.show_result_preview.setChecked(False)
        self.assertTrue(ok.isEnabled())
        self.assertEqual(dialog.review_rows.count(),2)
        self.assertAlmostEqual(dialog.result_shape.volume,reviewed)
        self.assertNotIn('extrude_preview',manager.plotter.actors)
        self.assertTrue(manager.plotter.actors['main_part'].GetVisibility())
        self.assertIs(manager.parametric_graph,graph)
        dialog.show_result_preview.setChecked(True)
        self.assertIn('extrude_preview',manager.plotter.actors)
        dialog.accept()
        result=manager.parametric_graph.features[-1]
        self.assertIn(COMBINE_BODY_BATCH,result.parameters)
        editor=CombineDialog(manager,owner.window,feature_id=result.id)
        owner.show_scene_operation(editor,'Edit Combine')
        self.addCleanup(self.close_owned,editor)
        editor.show_result_preview.setChecked(False)
        self.assertTrue(editor.input_actor.GetVisibility())
        self.assertNotIn('extrude_preview',manager.plotter.actors)
        self.assertTrue(editor.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(),graph.to_data())

    def test_select_independent_targets_review_volumes_commit_and_edit(self):
        source = _frozen(*batch_stock())
        graph = FeatureGraph([source])
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        shape = manager.current_part
        picker_ids = [next(i for i, face in enumerate(shape.faces())
                           if any(face.is_same(f) for f in body.faces())) for body in shape.solids()]
        owner.command_actions['combine'].trigger()
        dialog = owner.active_operation_dialog
        self.addCleanup(self.close_owned, dialog)
        dialog.batch.setChecked(True)
        self.assertEqual(dialog.operation.currentData(), 'cut')
        self.assertFalse(dialog.operation.model().item(dialog.operation.findData('join')).isEnabled())
        for i in (0, 1):
            with patch.object(manager, '_get_face_under_mouse', return_value=(picker_ids[i], None)):
                dialog.scene_click()
        self.assertEqual(dialog.batch_targets, {0, 1})
        dialog.pick('tools')
        with patch.object(manager, '_get_face_under_mouse', return_value=(picker_ids[2], None)):
            dialog.scene_click()
        self.assertEqual(dialog.review_rows.count(), 2)
        self.assertIs(manager.parametric_graph, graph)
        self.assertIs(manager.current_part, shape)
        self.assertTrue(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled(), dialog.message.text())
        dialog.accept()
        result = manager.parametric_graph.features[-1]
        self.assertIn(COMBINE_BODY_BATCH, result.parameters)
        self.assertEqual(len(manager.graph_undo), 1)
        editor = CombineDialog(manager, owner.window, feature_id=result.id)
        owner.show_scene_operation(editor, 'Edit Combine')
        self.addCleanup(self.close_owned, editor)
        self.assertTrue(editor.batch.isChecked())
        self.assertEqual(editor.batch_targets, {0, 1})
        self.assertEqual(editor.review_rows.count(), 2)
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())

    def test_grouped_viewport_cannot_apply_draft_and_reopens_a_single_step(self):
        source = _frozen(*grouped_stock())
        graph = FeatureGraph([source])
        owner, manager = self.owner, self.owner.action_manager
        manager.install_parametric_graph(graph, reset_history=True)
        shape = manager.current_part
        picker_ids = [next(i for i, face in enumerate(shape.faces())
                           if any(face.is_same(f) for f in body.faces())) for body in shape.solids()]
        owner.command_actions['combine'].trigger()
        dialog = owner.active_operation_dialog
        self.addCleanup(self.close_owned, dialog)
        okay = dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok)

        def pick(kind, index):
            if dialog.pick_mode != kind:
                dialog.pick(kind)
            with patch.object(manager, '_get_face_under_mouse', return_value=(picker_ids[index], None)):
                dialog.scene_click()

        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        dialog.keep_tools.setChecked(True)
        pick('target', 0)
        pick('tools', 2)
        dialog.pick_mode = None
        dialog.update_preview()
        self.assertTrue(dialog.pin_group.isEnabled(), dialog.message.text())
        dialog.pin_group.click()
        self.assertEqual(dialog.group_list.count(), 1)
        self.assertFalse(okay.isEnabled())
        dialog.operation.setCurrentIndex(dialog.operation.findData('join'))
        dialog.keep_tools.setChecked(False)
        pick('target', 1)
        pick('tools', 3)
        dialog.pick_mode = None
        dialog.update_preview()
        self.assertTrue(dialog.pin_group.isEnabled(), dialog.message.text())
        self.assertFalse(okay.isEnabled())
        dialog.pin_group.click()
        self.assertEqual(dialog.group_list.count(), 2)
        self.assertEqual(dialog.review_rows.count(), 2)
        self.assertIs(manager.current_part, shape)
        self.assertTrue(okay.isEnabled(), dialog.message.text())
        okay.click()
        result = manager.parametric_graph.features[-1]
        self.assertIn(COMBINE_BODY_GROUPS, result.parameters)
        editor = CombineDialog(manager, owner.window, feature_id=result.id)
        owner.show_scene_operation(editor, 'Edit Combine')
        self.addCleanup(self.close_owned, editor)
        editor.group_list.setCurrentRow(0)
        editor.edit_group.click()
        self.assertEqual(editor.target, 0)
        self.assertTrue(editor.keep_tools.isChecked())
        editor.discard_group.click()
        self.assertEqual(editor.group_list.count(), 2)
        editor.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
