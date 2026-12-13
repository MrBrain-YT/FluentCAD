"""Directed Through All Intersect only clips the reviewed overlapping stock."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build123d as cad

from UI.model.extrude_cut_scope import INTERSECT_TARGETS, scoped_boolean
from UI.model.feature_graph import Feature
from UI.model.snapshot import load_snapshot, save_snapshot
import test_extrude_cut_scope as stock


def design():
    second, profile, graph = stock.design()
    edge_cut = profile.parameters
    for point in edge_cut['points'].values():
        point[1] += 4.
    profile = replace(profile, parameters=edge_cut)
    graph = graph.replacing(profile)
    behind = Feature.create('Stock behind', 'primitive', {
        'type': 'box', 'dimensions': [8., 8., 8.], 'position': [6., 0., -18.], 'operation': 'new_body',
    }, second.id)
    return behind, profile, graph.inserting(len(graph.features), [behind])


def bodies_by_name(graph, source=None):
    if source is None:
        source = graph.latest_solid_id
    return dict(zip(graph.body_names[source], graph.results[source].solids(), strict=True))


def volumes(shape):
    return sorted(round(body.volume, 6) for body in shape.solids())


class ExtrudeIntersectScopeTest(unittest.TestCase):
    def test_exact_intersect_keeps_originals_outside_positive_volume(self):
        touch = cad.Box(8., 8., 8.)
        miss = cad.Box(8., 8., 8.).translate((14., 0., 0.))
        tip = cad.Box(8., 8., 8.).translate((5., 5., 0.))
        base = cad.Part([touch, miss, tip])
        cutter = cad.Cylinder(5., 8.)
        result = scoped_boolean(base, cutter, (0, 1), 'intersect')
        self.assertEqual(result.touched, (0,))
        self.assertEqual(result.source_indices, (0, 1, 2))
        middle, last = result.shape.solids()[1:]
        self.assertTrue(middle.wrapped.IsSame(miss.solids()[0].wrapped))
        self.assertTrue(last.wrapped.IsSame(tip.solids()[0].wrapped))
        with self.assertRaisesRegex(ValueError, 'does not overlap'):
            scoped_boolean(base, cutter, (1,), 'intersect')
        all_inside = scoped_boolean(base, cad.Box(10., 10., 10.), (0,), 'intersect')
        self.assertEqual(all_inside.touched, (0,))
        self.assertTrue(all_inside.shape.solids()[0].wrapped.IsSame(touch.solids()[0].wrapped))

    def test_intersect_and_cut_preserve_individual_lineage_for_two_changed_bodies(self):
        base, profile, graph = design()
        names = graph.body_names[base.id]
        expected = ((INTERSECT_TARGETS, 'intersect', [32., 32., 512.]),
                    ('extrude_cut_targets', 'cut', [480., 480., 512.]))
        for field, mode, wanted in expected:
            with self.subTest(operation=mode):
                feature = Feature.create('Scoped', 'extrude', {
                    'operation': mode, 'extent': 'all', 'directional_all': True, 'base_id': base.id,
                    field: {'mode': 'auto', 'bodies': list(names[:2])},
                }, profile.id)
                result = graph.inserting(len(graph.features), [feature])
                self.assertEqual(volumes(result.latest_solid), wanted)
                self.assertEqual(result.body_names[feature.id], names)
                self.assertTrue(bodies_by_name(result)[names[2]].wrapped.IsSame(
                    bodies_by_name(graph)[names[2]].wrapped))
                with TemporaryDirectory() as folder:
                    filename = Path(folder) / 'scope.fcad'
                    save_snapshot(filename, result.latest_solid, [], [], feature_graph=result)
                    with ZipFile(filename) as archive:
                        manifest = json.loads(archive.read('manifest.json'))
                    self.assertEqual(manifest['version'], 44)
                    reopened = load_snapshot(filename, include_feature_graph=True)[-1]
                    self.assertEqual(reopened.body_names[feature.id], names)
                    self.assertEqual(volumes(reopened.latest_solid), wanted)

    def test_split_retains_two_geometry_results_without_assigning_parent_to_one_child(self):
        stock_a = Feature.create('Stock', 'primitive', {'type': 'box', 'dimensions': [8., 8., 8.]})
        datum = Feature.create('Below', 'datum_plane', {'origin': [0., 0., -8.]})
        profile = Feature.create('Slice', 'rectangle_sketch', {'width': 2., 'height': 9.}, datum.id)
        from UI.model.feature_graph import FeatureGraph

        graph = FeatureGraph([stock_a, datum, profile])
        target, = graph.body_names[stock_a.id]
        cut = Feature.create('Split cut', 'extrude', {
            'operation': 'cut', 'extent': 'all', 'directional_all': True, 'base_id': stock_a.id,
            'extrude_cut_targets': {'mode': 'auto', 'bodies': [target]},
        }, profile.id)
        final = graph.inserting(len(graph.features), [cut])
        self.assertEqual(volumes(final.latest_solid), [192., 192.])
        self.assertEqual(final.body_names[cut.id], (None, None))
        incompatible = replace(cut, parameters={**cut.parameters, INTERSECT_TARGETS: {
            'mode': 'keep', 'bodies': [target]}})
        with self.assertRaisesRegex(ValueError, 'does not match'):
            graph.inserting(len(graph.features), [incompatible])


class ExtrudeIntersectScopeNativeTest(unittest.TestCase):
    def test_browser_visibility_and_flip_do_not_remove_unreviewed_bodies(self):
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
        left, right, behind = graph.body_names[base.id]
        browser._set_object_checked(('body', 1), False)
        manager.show_browser_sketch(profile.id)
        i = next(i for i, record in enumerate(manager.profiles) if record.get('sketch_id') == profile.id)
        manager.selected_profile_indices = [i]
        manager._refresh_profile_selection()

        owner.open_extrude_command()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.operation.setCurrentIndex(dialog.operation.findData('intersect'))
        dialog.extent.setCurrentIndex(dialog.extent.findData('all'))
        dialog.flush_preview()
        self.assertTrue(dialog.form.isRowVisible(dialog.intersect_scope_mode))
        self.assertFalse(dialog.form.isRowVisible(dialog.cut_scope_mode))
        self.assertEqual(dialog.intersect_scope_mode.currentData(), 'auto')
        self.assertEqual(volumes(dialog.result_shape), [32., 512., 512.])
        self.assertEqual(dialog.feature_options()[INTERSECT_TARGETS]['bodies'], [left])
        browser._set_object_checked(('body', 1), True)
        dialog.flush_preview()
        self.assertEqual(volumes(dialog.result_shape), [32., 32., 512.])
        self.assertEqual(dialog.feature_options()[INTERSECT_TARGETS]['bodies'], [left, right])
        dialog.reverse.setChecked(True)
        dialog.flush_preview()
        self.assertEqual(dialog.feature_options()[INTERSECT_TARGETS]['bodies'], [behind])
        self.assertEqual(volumes(dialog.result_shape), [32., 512., 512.])
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            warning.assert_not_called()
        result = manager.parametric_graph
        feature = result.features[-1]
        self.assertEqual(result.body_names[feature.id], (left, right, behind))
        self.assertEqual(feature.parameters[INTERSECT_TARGETS], {'mode': 'auto', 'bodies': [behind]})
        owner.edit_profile_operation(feature)
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertEqual(dialog.intersect_scope_mode.currentData(), 'keep')
        self.assertEqual(volumes(dialog.result_shape), [32., 512., 512.])
        dialog.reverse.setChecked(False)
        dialog.flush_preview()
        self.assertIsNone(dialog.result_shape)
        self.assertIn('does not overlap', dialog.message.text())
        dialog.intersect_scope_mode.setCurrentIndex(dialog.intersect_scope_mode.findData('auto'))
        dialog.flush_preview()
        self.assertEqual(volumes(dialog.result_shape), [32., 32., 512.])
        dialog.reject()
        self.assertEqual(manager.parametric_graph.to_data(), result.to_data())
