"""Reviewed Cut bodies are actual touched material and persist independently of visibility."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from zipfile import ZipFile

import build123d as cad

from UI.model.extrude_cut_scope import CUT_TARGETS, cut_target_indices, scoped_cut
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot


def design():
    first = Feature.create('Stock A', 'primitive', {'type': 'box', 'dimensions': [8., 8., 8.]})
    second = Feature.create('Stock B', 'primitive', {
        'type': 'box', 'dimensions': [8., 8., 8.], 'position': [12., 0., 0.],
        'operation': 'new_body',
    }, first.id)
    datum = Feature.create('Start below stock', 'datum_plane', {'origin': [6., 0., -8.]})
    profile = Feature.create('Across both', 'planar_sketch', {
        'points': {'A': [-15., -.5], 'B': [15., -.5], 'C': [15., .5], 'D': [-15., .5]},
        'entities': [{'type': 'line', 'points': ['A', 'B', 'C', 'D', 'A']}],
    }, datum.id)
    return second, profile, FeatureGraph([first, second, datum, profile])


class ExtrudeCutScopeTest(unittest.TestCase):
    def test_exact_capture_excludes_bbox_only_candidates_and_can_remove_one_whole_body(self):
        touch = cad.Box(8., 8., 8.)
        miss = cad.Box(8., 8., 8.).translate((14., 0., 0.))
        part = cad.Part([touch, miss])
        removal = cad.Box(9., 9., 9.)
        result, indices = scoped_cut(part, removal, [0, 1])
        self.assertEqual(indices, (0,))
        remaining, = result.solids()
        self.assertTrue(remaining.wrapped.IsSame(miss.solids()[0].wrapped))
        self.assertAlmostEqual(result.volume, miss.volume)
        with self.assertRaisesRegex(ValueError, 'does not remove'):
            scoped_cut(part, removal, [1])

    def test_saved_cut_only_targets_original_body_and_keeps_other_brep_identity(self):
        base, profile, graph = design()
        shapes = graph.results[base.id]
        names = graph.body_names[base.id]
        self.assertEqual(len(names), 2)
        left = min(range(2), key=lambda index: shapes.solids()[index].center().X)
        right = 1 - left
        params = {'operation': 'cut', 'distance': 18., 'base_id': base.id,
                  CUT_TARGETS: {'mode': 'keep', 'bodies': [names[left]]}}
        feature = Feature.create('Cut first body only', 'extrude', params, profile.id)
        final = graph.inserting(len(graph.features), [feature])
        untouched = next(body for body in final.latest_solid.solids() if body.wrapped.IsSame(shapes.solids()[right].wrapped))
        self.assertAlmostEqual(untouched.volume, 512.)
        self.assertAlmostEqual(final.latest_solid.volume, 960.)
        self.assertEqual(cut_target_indices([names[left]], names, shapes), (left,))
        with self.assertRaisesRegex(ValueError, 'missing'):
            final.replacing(replace(feature, parameters={**params, CUT_TARGETS: {'mode': 'keep', 'bodies': ['missing']}}))
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'cut.fcad'
            save_snapshot(filename, final.latest_solid, [], [], feature_graph=final)
            with ZipFile(filename) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], 44)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), final.to_data())
            self.assertAlmostEqual(reopened.latest_solid.volume, final.latest_solid.volume)


class ExtrudeCutScopeNativeTest(unittest.TestCase):
    def test_create_respects_hidden_body_and_edit_can_keep_or_recompute_selection(self):
        from unittest.mock import patch

        from PySide6 import QtWidgets

        import test_fusion_fillet_flow as flow
        from UI.main.model_browser import ModelBrowser
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        fixture = flow.FusionModifyFlowTest()
        fixture.setUpClass()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        owner, manager = fixture.owner, fixture.owner.action_manager
        base, profile, graph = design()
        manager.install_parametric_graph(graph, reset_history=True)
        browser = owner.model_browser = ModelBrowser(owner.window)
        browser.refresh(manager)
        names = graph.body_names[base.id]
        ordered = tuple(sorted(zip(names, manager.current_part.solids()), key=lambda pair: pair[1].center().X))
        left, right = ordered[0][0], ordered[1][0]

        def visibility(body_id, shown):
            current = manager.parametric_graph
            ids = current.body_names[current.latest_solid_id]
            browser.refresh(manager)
            index = ids.index(body_id)
            browser._set_object_checked(('body', index), shown)

        def volumes(shape):
            return [round(body.volume, 6) for body in sorted(shape.solids(), key=lambda body: body.center().X)]

        visibility(right, False)
        self.assertIn(right, owner.hidden_extrude_body_ids())
        manager.show_browser_sketch(profile.id)
        index = next(i for i, record in enumerate(manager.profiles) if record.get('sketch_id') == profile.id)
        manager.selected_profile_indices = [index]
        manager._refresh_profile_selection()
        owner.open_extrude_command()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        dialog.distance.setValue(8.)
        dialog.flush_preview()
        self.assertEqual(dialog.cut_scope_mode.currentData(), 'auto')
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertEqual(volumes(dialog.result_shape), [480., 512.])
        self.assertIs(manager.parametric_graph, graph)
        visibility(right, True)
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        dialog.flush_preview()
        self.assertEqual(volumes(dialog.result_shape), [480., 480.])
        visibility(right, False)
        dialog.flush_preview()
        self.assertEqual(volumes(dialog.result_shape), [480., 512.])
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            warning.assert_not_called()
        new = manager.parametric_graph
        feature = new.features[-1]
        self.assertEqual(feature.parameters[CUT_TARGETS], {'mode': 'auto', 'bodies': [left]})
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertEqual(volumes(new.latest_solid), [480., 512.])

        visibility(right, True)
        visibility(left, False)
        self.assertIn(left, owner.hidden_extrude_body_ids())
        self.assertNotIn(right, owner.hidden_extrude_body_ids())
        owner.edit_profile_operation(feature)
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertEqual(dialog.cut_scope_mode.currentData(), 'keep')
        self.assertEqual(volumes(dialog.result_shape), [480., 512.])
        dialog.cut_scope_mode.setCurrentIndex(dialog.cut_scope_mode.findData('auto'))
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertEqual(volumes(dialog.result_shape), [512., 480.])
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            warning.assert_not_called()
        result = manager.parametric_graph
        self.assertEqual(result.features[-1].id, feature.id)
        self.assertEqual(result.features[-1].parameters[CUT_TARGETS], {'mode': 'auto', 'bodies': [right]})
        self.assertEqual(volumes(result.latest_solid), [512., 480.])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), new.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
