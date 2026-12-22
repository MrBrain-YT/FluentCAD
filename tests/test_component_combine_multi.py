"""Shared and mixed Combine recipes replay atomically inside one occurrence."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import build123d as cad
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.combine_dialog import CombineDialog
from UI.model.ActionManager import ActionManager
from UI.model.combine_body_batch import COMBINE_BODY_BATCH
from UI.model.combine_body_groups import COMBINE_BODY_GROUPS
from UI.model.component_combine_multi import (
    COMPONENT_COMBINE_MULTI, COMPONENT_COMBINE_MULTI_ARCHIVE, pack_component_combine_multi,
)
from UI.model.component_graph import new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.legacy_conversion import encode_body
from UI.model.snapshot import load_snapshot, save_snapshot
from test_sheet_base_flange import archive_version
from test_sketch_scene_constraints import dispose_viewport_test_widget


def setup_combine(foreign_x=80):
    bodies = tuple(cad.Solid.make_box(*size, plane=cad.Plane(origin=(x, 0, 0))) for size, x in (
        ((2, 2, 2), foreign_x),
        ((8, 6, 4), 0),
        ((8, 6, 4), 12),
        ((8, 6, 4), 6),
        ((4, 6, 4), 18),
    ))
    base = Feature.create('Stock', 'frozen_body', {'brep': encode_body(cad.Part(bodies))})
    graph = FeatureGraph([base])
    names = graph.body_names[base.id]
    owner = Feature.create('Multi-tool tooling', 'component_create', new_component_parameters('Multi-tool tooling'))
    assignment = Feature.create('Tooling members', 'component_assign', {
        'body_ids': list(names[1:]), 'destination': owner.id,
    }, base.id)
    return graph.inserting(1, [owner, assignment]), owner, names


def row(target, tool, operation, keep):
    return {'target': target, 'tools': [tool], 'operation': operation, 'keep_tools': keep}


def reviewed(graph, owner, recipe):
    return Feature.create('Reviewed component Combine', 'combine', pack_component_combine_multi(
        owner.id, owner.parameters['occurrence_id'], recipe), graph.latest_solid_id)


class ActiveComponentCombineMultiTest(TestCase):
    def test_batch_cut_and_intersect_consume_only_shared_tool_after_both_targets(self):
        graph, owner, names = setup_combine()
        for operation, volume in (('cut', 144), ('intersect', 48)):
            with self.subTest(operation=operation):
                recipe = {COMBINE_BODY_BATCH: [names[1], names[2]], 'tools': [names[3]],
                          'operation': operation, 'keep_tools': False}
                step = reviewed(graph, owner, recipe)
                result = graph.inserting(len(graph.features), [step])
                self.assertIn(owner.id, feature_dependencies(step))
                self.assertEqual(result.body_names[step.id], (*names[:3], names[4]))
                self.assertEqual(result.reviewed_touched[step.id], names[1:4])
                old, actual = graph.latest_solid.solids(), result.latest_solid.solids()
                self.assertTrue(old[0].is_same(actual[0]))
                self.assertTrue(old[4].is_same(actual[3]))
                self.assertEqual([round(s.volume) for s in actual], [8, volume, volume, 96])

    def test_mixed_groups_join_and_cut_stay_owned_and_restore_from_archive(self):
        graph, owner, names = setup_combine()
        recipe = {COMBINE_BODY_GROUPS: [
            row(names[2], names[4], 'join', False),
            row(names[1], names[3], 'cut', True),
        ]}
        step = reviewed(graph, owner, recipe)
        result = graph.inserting(len(graph.features), [step])
        with TemporaryDirectory() as folder:
            save = Path(folder, 'owned-mixed-combine.fcad')
            save_snapshot(save, result.latest_solid, [], [], feature_graph=result)
            self.assertEqual(archive_version(save), COMPONENT_COMBINE_MULTI_ARCHIVE)
            loaded = load_snapshot(save, include_feature_graph=True)[-1]
        self.assertEqual(loaded.feature_step(step.id), step)
        self.assertEqual(loaded.body_names[step.id], names[:4])
        self.assertEqual(loaded.reviewed_touched[step.id], (names[1], names[2], names[4]))
        self.assertEqual([round(s.volume) for s in loaded.latest_solid.solids()], [8, 144, 240, 192])
        self.assertTrue(graph.latest_solid.solids()[3].is_same(result.latest_solid.solids()[3]))

    def test_joint_protection_rejects_join_claim_against_other_stock_and_foreign_input(self):
        graph, owner, names = setup_combine(21)
        before = graph.to_data()
        recipe = {COMBINE_BODY_GROUPS: [
            row(names[1], names[3], 'cut', True),
            row(names[2], names[4], 'join', False),
        ]}
        with self.assertRaisesRegex(ValueError, 'overlaps another unreviewed body'):
            graph.inserting(len(graph.features), [reviewed(graph, owner, recipe)])
        recipe[COMBINE_BODY_GROUPS][1]['tools'] = [names[0]]
        with self.assertRaisesRegex(ValueError, 'same component'):
            graph.inserting(len(graph.features), [reviewed(graph, owner, recipe)])
        self.assertEqual(before, graph.to_data())

    def test_archive_shape_validation_rejects_cross_role_and_unstable_references(self):
        graph, owner, names = setup_combine()
        recipe = {COMBINE_BODY_BATCH: [names[1], names[2]], 'tools': [names[3]],
                  'operation': 'intersect', 'keep_tools': True}
        for field, value in ((COMBINE_BODY_BATCH, [names[1], names[1]]),
                             ('tools', [names[2]]), ('tools', [{'index': 3}]), ('operation', 'join'),
                             ('keep_tools', 1)):
            with self.subTest(field=field, value=value):
                invalid = deepcopy(recipe)
                invalid[field] = value
                with self.assertRaisesRegex(ValueError, 'separate owned'):
                    reviewed(graph, owner, invalid)


class ActiveComponentCombineMultiViewportTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.graph, self.owner, self.names = setup_combine()
        self.plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(self.plotter.close)
        self.plotter.suppress_rendering = True
        self.manager = ActionManager(self.plotter)
        self.manager.install_parametric_graph(self.graph, reset_history=True)
        self.manager.active_component_occurrence = self.owner.parameters['occurrence_id']
        self.dialog = CombineDialog(self.manager)
        self.addCleanup(dispose_viewport_test_widget, self.dialog)

    def test_scoped_shared_tool_review_rows_and_root_editor(self):
        dialog = self.dialog
        dialog.batch.setChecked(True)
        dialog.batch_targets = {1, 2}
        dialog.tools = {3}
        dialog.pick_mode = None
        dialog.update_preview()
        self.assertEqual(dialog.review_rows.count(), 2)
        feature = dialog.candidate.feature_step(dialog.candidate.latest_solid_id)
        self.assertIn(COMPONENT_COMBINE_MULTI, feature.parameters)
        self.assertEqual(feature.parameters[COMBINE_BODY_BATCH], list(self.names[1:3]))
        self.assertIs(self.manager.parametric_graph, self.graph)
        result = dialog.candidate
        dialog.reject()
        self.manager.install_parametric_graph(result, component_new_body=True)
        self.manager.active_component_occurrence = None
        editor = CombineDialog(self.manager, feature_id=feature.id)
        self.addCleanup(dispose_viewport_test_widget, editor)
        self.assertTrue(editor.batch.isChecked())
        self.assertEqual(editor.batch_targets, {1, 2})
        self.assertEqual(editor.review_rows.count(), 2)
        editor.reject()

    def test_scoped_group_buttons_build_a_single_owned_candidate(self):
        dialog = self.dialog
        for target, tools, operation in ((1, {3}, 'cut'), (2, {4}, 'join')):
            dialog.target, dialog.tools, dialog.pick_mode = target, tools, None
            dialog.operation.setCurrentIndex(dialog.operation.findData(operation))
            dialog.keep_tools.setChecked(True)
            dialog.update_preview()
            self.assertTrue(dialog.pin_group.isEnabled(), dialog.message.text())
            dialog.pin_group.click()
        self.assertEqual(dialog.group_list.count(), 2)
        self.assertIsNotNone(dialog.candidate, dialog.message.text())
        feature = dialog.candidate.feature_step(dialog.candidate.latest_solid_id)
        self.assertEqual(len(feature.parameters[COMBINE_BODY_GROUPS]), 2)
        self.assertEqual(feature.parameters[COMPONENT_COMBINE_MULTI]['component'], self.owner.id)
        self.assertEqual(len(dialog.candidate.features), len(self.graph.features) + 1)
        self.assertIs(self.manager.parametric_graph, self.graph)
        dialog.reject()
