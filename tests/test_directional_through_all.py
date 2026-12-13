"""Directed Through All starts at the profile/start object and respects Flip."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from zipfile import ZipFile

import build123d as cad

from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.solid_operations import build_extrusion


class DirectionalThroughAllTest(unittest.TestCase):
    def setUp(self):
        self.face = cad.Rectangle(2., 2.).faces()[0]
        self.stock = cad.Part([cad.Box(8., 8., 4.).translate((0., 0., -7.)),
                               cad.Box(8., 8., 4.).translate((0., 0., 7.))])

    @staticmethod
    def volumes(result):
        return [round(body.volume, 6) for body in sorted(result.solids(), key=lambda solid: solid.center().Z)]

    def test_flip_cuts_only_the_selected_side_legacy_keeps_bidirectional_behavior(self):
        args = (self.face, (0., 0., 1.), 0., 'cut', self.stock)
        self.assertEqual(self.volumes(build_extrusion(*args, extent='all')), [240., 240.])
        front = build_extrusion(*args, extent='all', directional_all=True)
        rear = build_extrusion(*args, extent='all', directional_all=True, reverse=True)
        self.assertEqual(self.volumes(front), [256., 240.])
        self.assertEqual(self.volumes(rear), [240., 256.])
        with self.assertRaisesRegex(ValueError, 'requires a Through All'):
            build_extrusion(self.face, (0., 0., 1.), 3., 'cut', self.stock, directional_all=True)

    def test_plane_and_offset_start_are_applied_before_directed_cut(self):
        args = (self.face, (0., 0., 1.), 0., 'cut', self.stock)
        start = cad.Plane(origin=(0., 0., 7.5))
        cut = build_extrusion(*args, extent='all', directional_all=True, start=start, offset=.5)
        self.assertEqual(self.volumes(cut), [256., 252.])
        oblique = cad.Plane(origin=(0., 0., 8.), z_dir=(0., .2, 1.))
        cut = build_extrusion(*args, extent='all', directional_all=True, start=oblique)
        self.assertEqual(self.volumes(cut), [256., 252.])

    def test_new_flag_survives_exact_archive_and_two_side_extents_are_independent(self):
        front = Feature.create('Front', 'primitive', {'type': 'box', 'dimensions': [8., 8., 4.],
                                                       'position': [0., 0., 7.]})
        back = Feature.create('Back', 'primitive', {'type': 'box', 'dimensions': [8., 8., 4.],
                                                     'position': [0., 0., -7.]}, front.id)
        plane = Feature.create('Source', 'datum_plane', {})
        profile = Feature.create('Rectangle', 'rectangle_sketch', {'width': 2., 'height': 2.}, plane.id)
        graph = FeatureGraph([front, back, plane, profile])
        cut = Feature.create('Directed cut', 'extrude', {
            'operation': 'cut', 'extent': 'all', 'base_id': back.id, 'directional_all': True, 'reverse': True,
            'second_extent': 'distance', 'second_distance': 6.,
        }, profile.id)
        result = graph.inserting(len(graph.features), [cut])
        self.assertEqual(self.volumes(result.latest_solid), [240., 252.])
        with TemporaryDirectory() as folder:
            filename = Path(folder) / 'all.fcad'
            save_snapshot(filename, result.latest_solid, [], [], feature_graph=result)
            with ZipFile(filename) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['version'], 44)
            reopened = load_snapshot(filename, include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(), result.to_data())
            self.assertEqual(self.volumes(reopened.latest_solid), [240., 252.])


class DirectionalThroughAllNativeTest(unittest.TestCase):
    def test_flip_panel_preview_commit_and_legacy_timeline_reopen(self):
        from unittest.mock import patch

        from PySide6 import QtWidgets

        import test_fusion_fillet_flow as flow
        from test_sketch_scene_constraints import dispose_viewport_test_widget

        fixture = flow.FusionModifyFlowTest()
        fixture.setUpClass()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        owner, manager = fixture.owner, fixture.owner.action_manager
        front = Feature.create('Front', 'primitive', {'type': 'box', 'dimensions': [8., 8., 4.],
                                                       'position': [0., 0., 7.]})
        back = Feature.create('Back', 'primitive', {'type': 'box', 'dimensions': [8., 8., 4.],
                                                     'position': [0., 0., -7.]}, front.id)
        plane = Feature.create('Source', 'datum_plane', {})
        profile = Feature.create('Rectangle', 'planar_sketch', {
            'points': {'A': [-1., -1.], 'B': [1., -1.], 'C': [1., 1.], 'D': [-1., 1.]},
            'entities': [{'type': 'line', 'points': ['A', 'B', 'C', 'D', 'A']}],
        }, plane.id)
        graph = FeatureGraph([front, back, plane, profile])
        manager.install_parametric_graph(graph, reset_history=True)
        manager.show_browser_sketch(profile.id)
        index = next(i for i, record in enumerate(manager.profiles) if record.get('sketch_id') == profile.id)
        manager.selected_profile_indices = [index]
        manager._refresh_profile_selection()

        owner.open_extrude_command()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertEqual(dialog.operation.currentData(), 'join')
        dialog.operation.setCurrentIndex(dialog.operation.findData('cut'))
        dialog.extent.setCurrentIndex(dialog.extent.findData('all'))
        dialog.flush_preview()
        volumes = DirectionalThroughAllTest.volumes
        self.assertTrue(dialog.form.isRowVisible(dialog.reverse))
        self.assertTrue(dialog.form.isRowVisible(dialog.start))
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        forward_volumes = volumes(dialog.result_shape)
        self.assertEqual(sorted(forward_volumes), [240., 256.])

        dialog.reverse.setChecked(True)
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertEqual(volumes(dialog.result_shape), forward_volumes[::-1])
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            warning.assert_not_called()
        result = manager.parametric_graph
        directed = result.features[-1]
        self.assertTrue(directed.parameters['directional_all'])
        self.assertTrue(directed.parameters['reverse'])
        self.assertEqual(volumes(result.latest_solid), forward_volumes[::-1])

        owner.edit_profile_operation(directed)
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertTrue(dialog.reverse.isChecked())
        self.assertTrue(dialog.form.isRowVisible(dialog.reverse))
        self.assertEqual(volumes(dialog.result_shape), forward_volumes[::-1])
        dialog.reject()
        self.assertTrue(manager.undo_solid())

        legacy = Feature.create('Old Cut', 'extrude', {
            'operation': 'cut', 'extent': 'all', 'base_id': back.id,
        }, profile.id)
        legacy_graph = graph.inserting(len(graph.features), [legacy])
        manager.install_parametric_graph(legacy_graph, reset_history=True)
        owner.edit_profile_operation(legacy)
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertFalse(dialog.form.isRowVisible(dialog.reverse))
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertEqual(volumes(dialog.result_shape), [240., 240.])
        dialog.reject()
        self.assertIs(manager.parametric_graph, legacy_graph)
