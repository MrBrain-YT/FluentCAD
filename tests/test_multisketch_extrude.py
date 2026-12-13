"""One associative Extrude from multiple saved, coplanar sketch profiles."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, feature_dependencies
from UI.model.snapshot import load_snapshot, save_snapshot


def rectangle(support, label, width, x=0.):
    return Feature.create(label, 'planar_sketch', {
        'points': {'A': [x - width / 2, -1.], 'B': [x + width / 2, -1.],
                   'C': [x + width / 2, 1.], 'D': [x - width / 2, 1.]},
        'entities': [{'type': 'line', 'points': ['A', 'B', 'C', 'D', 'A']}],
    }, support.id)


def design():
    plane_a = Feature.create('Main plane', 'datum_plane', {'origin': [0., 0., 7.]})
    plane_b = Feature.create('Flipped plane', 'datum_plane', {'origin': [12., 0., 7.], 'normal': [0., 0., -1.]})
    plane_c = Feature.create('Other plane', 'datum_plane', {'origin': [22., 0., 8.]})
    a, b, c = (rectangle(plane, name, width) for plane, name, width in (
        (plane_a, 'A', 2.), (plane_b, 'B', 4.), (plane_c, 'C', 9.)))
    return FeatureGraph([plane_a, a, plane_b, b, plane_c, c]), a, b, c, plane_b


def params(graph, *sources):
    return [{'sketch_id': source.id, **ActionManager.profile_selection_parameters(graph.results[source.id], 0)}
            for source in sources]


def body_geometry(part):
    return sorted((round(body.volume, 6), round(body.center().Z, 6)) for body in part.solids())


class MultiSketchExtrudeTest(unittest.TestCase):
    def test_exact_two_distinct_coplanar_frames_and_snapshot(self):
        graph, first, second, _, _ = design()
        extrude = Feature.create('Both', 'extrude', {'distance': 3., 'profiles': params(graph, first, second)}, first.id)
        final = graph.inserting(len(graph.features), [extrude])
        self.assertEqual(body_geometry(final.latest_solid), [(12., 8.5), (24., 8.5)])
        self.assertEqual(feature_dependencies(extrude), {first.id, second.id})
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'multiple-sketches.fcad'
            save_snapshot(filename, final.latest_solid, [], [], feature_graph=final)
            with ZipFile(filename) as archive:
                files = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(files['manifest.json'])
            self.assertEqual(manifest['version'], 44)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), final.to_data())
            self.assertEqual(body_geometry(reopened.latest_solid), [(12., 8.5), (24., 8.5)])
            manifest['version'] = 43
            files['manifest.json'] = json.dumps(manifest)
            with ZipFile(filename, 'w') as archive:
                for name, value in files.items():
                    archive.writestr(name, value)
            with self.assertRaisesRegex(ValueError, 'profile/extent'):
                load_snapshot(filename, include_feature_graph=True)

    def test_rebuild_updates_secondary_sketch_and_its_suppression_propagates(self):
        graph, first, second, _, secondary_plane = design()
        extrude = Feature.create('Both', 'extrude', {'distance': 3., 'profiles': params(graph, first, second)}, first.id)
        final = graph.inserting(len(graph.features), [extrude])
        edit = second.parameters
        edit['points']['B'][0] = edit['points']['C'][0] = 3.
        edited = final.replacing(replace(second, parameters=edit))
        self.assertEqual(body_geometry(edited.latest_solid), [(12., 8.5), (30., 8.5)])
        self.assertEqual(edited.body_names[extrude.id], final.body_names[extrude.id])
        suppressed = final.replacing(replace(second, suppressed=True))
        self.assertIn(extrude.id, suppressed.blocked)
        self.assertNotIn(extrude.id, suppressed.results)
        lifted = {**secondary_plane.parameters, 'origin': [12., 0., 7.001]}
        with self.assertRaisesRegex(ValueError, 'same plane'):
            final.replacing(replace(secondary_plane, parameters=lifted))

    def test_profile_repair_identifies_the_actual_secondary_sketch(self):
        from UI.main.reference_repair_dialog import failed_selections

        graph, first, second, _, _ = design()
        refs = params(graph, first, second)
        refs[1].pop('profile_witness', None)
        refs[1]['profile_key'] = 'missing-secondary-region'
        feature = Feature.create('Both', 'extrude', {'distance': 3., 'profiles': refs}, first.id)
        issue, = failed_selections(graph, feature)
        path, reference, _ = issue
        self.assertEqual(path, ('profiles', 1))
        self.assertEqual(reference['feature_id'], second.id)

    def test_invalid_or_duplicate_sources_are_not_silently_truncated(self):
        graph, first, second, off_plane, _ = design()
        for sources, message in (
            ((first, off_plane), 'same plane'),
            ((first, first, second), 'more than once'),
            ((second, first), 'at least two coplanar'),
        ):
            with self.subTest(sources=[item.name for item in sources]):
                extrude = Feature.create('Both', 'extrude', {'distance': 3., 'profiles': params(graph, *sources)}, first.id)
                with self.assertRaisesRegex(ValueError, message):
                    graph.inserting(len(graph.features), [extrude])


class MultiSketchExtrudeNativeTest(unittest.TestCase):
    def test_browser_adds_profiles_and_timeline_edit_reopens_both(self):
        from unittest.mock import patch

        from PySide6 import QtCore, QtWidgets

        import test_fusion_fillet_flow as flow
        from UI.main.model_browser import ModelBrowser
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        fixture = flow.FusionModifyFlowTest()
        fixture.setUpClass()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        owner, manager = fixture.owner, fixture.owner.action_manager
        graph, first, second, other, _ = design()
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        owner.model_browser = ModelBrowser(owner.window)
        owner.model_browser.refresh(manager)
        owner.open_extrude_command()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.distance.setValue(3.)

        def click(sketch, *, additive=False):
            row = QtWidgets.QTreeWidgetItem()
            row.setData(0, owner.model_browser.OBJECT_ROLE, ('sketch', sketch.id))
            modifier = QtCore.Qt.KeyboardModifier.ControlModifier if additive else QtCore.Qt.KeyboardModifier.NoModifier
            with patch.object(QtWidgets.QApplication, 'keyboardModifiers', return_value=modifier):
                owner.pick_extrusion_browser_sketch(row, 0)
            dialog.flush_preview()

        click(first)
        self.assertEqual(body_geometry(dialog.result_shape), [(12., 8.5)])
        self.assertIn('extrude_preview', manager.plotter.actors)
        click(other, additive=True)
        self.assertIsNone(dialog.result_shape)
        self.assertNotIn('extrude_preview', manager.plotter.actors)
        self.assertFalse(dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).isEnabled())
        self.assertIn('same plane', dialog.message.text())
        self.assertIs(manager.parametric_graph, graph)
        click(first)
        click(second, additive=True)
        self.assertEqual(body_geometry(dialog.result_shape), [(12., 8.5), (24., 8.5)])
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            warning.assert_not_called()
        committed = manager.parametric_graph
        feature = committed.features[-1]
        self.assertEqual([item['sketch_id'] for item in feature.parameters['profiles']], [first.id, second.id])
        owner.edit_profile_operation(feature)
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertEqual(body_geometry(dialog.result_shape), [(12., 8.5), (24., 8.5)])
        dialog.distance.setValue(5.)
        dialog.flush_preview()
        self.assertEqual(body_geometry(dialog.result_shape), [(20., 9.5), (40., 9.5)])
        dialog.reject()
        self.assertEqual(manager.parametric_graph.to_data(), committed.to_data())
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), committed.to_data())

        # The consumed sketch is still an independent definition. Its Browser
        # eye brings back the same exact profile for a second operation.
        owner.model_browser.refresh(manager)
        key = ('sketch', first.id)
        self.assertIn(key, owner.model_browser.object_rows)
        owner.model_browser._set_object_checked(key, False)
        owner.model_browser._set_object_checked(key, True)
        profile = next(item for item in manager.profiles if item.get('sketch_id') == first.id)
        self.assertTrue(manager.plotter.actors[profile['name']].GetVisibility())
        picked = manager.profiles.index(profile)
        manager.selected_profile_indices = [picked]
        manager._refresh_profile_selection()
        owner.open_extrude_command()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.operation.setCurrentIndex(dialog.operation.findData('new_body'))
        dialog.distance.setValue(-2.)
        dialog.flush_preview()
        self.assertEqual(body_geometry(dialog.result_shape), [(8., 6.), (12., 8.5), (24., 8.5)])
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            warning.assert_not_called()
        second_operation = manager.parametric_graph.features[-1]
        self.assertEqual(second_operation.input_id, first.id)
        self.assertNotEqual(second_operation.id, feature.id)
        self.assertEqual(body_geometry(manager.parametric_graph.latest_solid), [(8., 6.), (12., 8.5), (24., 8.5)])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), committed.to_data())
