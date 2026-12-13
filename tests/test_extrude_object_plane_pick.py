"""Named datum selection in the live Extrude canvas is associative."""
import unittest
from unittest.mock import patch

from PySide6 import QtWidgets

import test_fusion_fillet_flow as flow
from test_multisketch_extrude import rectangle
from test_sketch_scene_constraints import dispose_viewport_test_widget
from UI.model.feature_graph import Feature, FeatureGraph


class ExtrudeDatumPickerTest(unittest.TestCase):
    def test_owner_picks_tilted_start_and_end_planes_and_reopens_live_relation(self):
        fixture = flow.FusionModifyFlowTest()
        fixture.setUpClass()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        owner, manager = fixture.owner, fixture.owner.action_manager
        base = Feature.create('Source plane', 'datum_plane', {})
        profile = rectangle(base, 'Profile', 3.)
        start = Feature.create('Angled start', 'datum_plane', {'origin': [0., 0., 3.], 'normal': [.2, 0., 1.]})
        stop = Feature.create('Destination', 'datum_plane', {'origin': [0., 0., 10.]})
        reverse = Feature.create('Opposite stop', 'datum_plane', {'origin': [0., 0., -4.]})
        graph = FeatureGraph([base, profile, start, stop, reverse])
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        manager.show_browser_sketch(profile.id)
        index = next(i for i, record in enumerate(manager.profiles) if record.get('sketch_id') == profile.id)
        manager.selected_profile_indices = [index]
        manager._refresh_profile_selection()

        plotter = manager.plotter
        camera = plotter.camera
        camera.focal_point = (0., 0., 4.)
        camera.position = (0., 0., 55.)
        camera.up = (0., 1., 0.)
        camera.parallel_projection = True
        camera.parallel_scale = 16.
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        owner.open_extrude_command()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)

        def click(point):
            plotter.renderer.SetWorldPoint(*point, 1.)
            plotter.renderer.WorldToDisplay()
            x, y = plotter.renderer.GetDisplayPoint()[:2]
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager.operation_scene_click()

        def visible_plane(feature):
            for plane in (start, stop, reverse):
                manager.set_datum_plane_visible(plane.id, plane.id == feature.id)
            plotter.reset_camera_clipping_range()
            plotter.render()

        dialog.start.setCurrentIndex(dialog.start.findData('plane'))
        dialog.offset.setValue(.5)
        dialog.flush_preview()
        self.assertTrue(dialog.form.isRowVisible(dialog.pick_start))
        dialog.pick_start.click()
        click((0., 0., 3.))
        self.assertTrue(dialog.picking_geometry)
        self.assertIn('visible named construction plane', dialog.message.text())
        visible_plane(start)
        click((0., 0., 3.))
        dialog.flush_preview()
        self.assertFalse(dialog.picking_geometry)
        self.assertEqual(dialog.start_plane.currentData(), {'kind': 'plane', 'feature_id': start.id})
        self.assertIn(start.name, dialog.pick_start.text())

        dialog.extent.setCurrentIndex(dialog.extent.findData('to_object'))
        dialog.target.setCurrentIndex(dialog.target.findData('plane'))
        dialog.target_offset.setValue(-1.)
        dialog.flush_preview()
        self.assertTrue(dialog.form.isRowVisible(dialog.pick_target))
        visible_plane(stop)
        dialog.pick_target.click()
        click((0., 0., 10.))
        dialog.flush_preview()
        self.assertEqual(dialog.target_plane.currentData(), {'kind': 'plane', 'feature_id': stop.id})
        self.assertFalse(dialog.picking_geometry)
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.volume, 33.)
        self.assertAlmostEqual(dialog.result_shape.bounding_box().max.Z, 9.)
        self.assertAlmostEqual(dialog.result_shape.bounding_box().min.Z, 3.2)

        dialog.direction.setCurrentIndex(dialog.direction.findData('two'))
        dialog.second_extent.setCurrentIndex(dialog.second_extent.findData('to_object'))
        dialog.second_target.setCurrentIndex(dialog.second_target.findData('plane'))
        dialog.second_target_offset.setValue(.5)
        dialog.flush_preview()
        self.assertTrue(dialog.form.isRowVisible(dialog.pick_second))
        visible_plane(reverse)
        dialog.pick_second.click()
        click((0., 0., -4.))
        dialog.flush_preview()
        self.assertEqual(dialog.second_plane.currentData(), {'kind': 'plane', 'feature_id': reverse.id})
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertAlmostEqual(dialog.result_shape.volume, 81.)
        self.assertAlmostEqual(dialog.result_shape.bounding_box().min.Z, -4.5)

        dialog.clear_pick_field(dialog.pick_second, 'second_selection')
        dialog.flush_preview()
        self.assertIsNone(dialog.second_plane.currentData())
        self.assertIsNone(dialog.result_shape)
        dialog.pick_second.click()
        click((0., 0., -4.))
        dialog.flush_preview()
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            warning.assert_not_called()
        result = manager.parametric_graph
        feature = result.features[-1]
        self.assertEqual(feature.parameters['start']['feature_id'], start.id)
        self.assertEqual(feature.parameters['target']['feature_id'], stop.id)
        self.assertEqual(feature.parameters['second_target']['feature_id'], reverse.id)
        self.assertAlmostEqual(result.latest_solid.volume, 81.)
        owner.edit_profile_operation(feature)
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertAlmostEqual(dialog.result_shape.volume, 81.)
        self.assertEqual(dialog.start_plane.currentData()['feature_id'], start.id)
        self.assertEqual(dialog.target_plane.currentData()['feature_id'], stop.id)
        self.assertEqual(dialog.second_plane.currentData()['feature_id'], reverse.id)
        dialog.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
