"""The regular Extrude panel picks and toggles exact coplanar stock faces."""
import unittest
from unittest.mock import patch

from PySide6 import QtWidgets

import test_fusion_fillet_flow as flow
from UI.model.feature_graph import Feature, FeatureGraph
from test_sketch_scene_constraints import dispose_viewport_test_widget


def stock():
    first = Feature.create('Stock A', 'primitive', {'type': 'box', 'dimensions': [4., 4., 4.],
                                                    'position': [-6., 0., 0.]})
    second = Feature.create('Stock B', 'primitive', {'type': 'box', 'dimensions': [4., 4., 4.],
                                                     'position': [3., 0., 0.]}, first.id)
    third = Feature.create('High', 'primitive', {'type': 'box', 'dimensions': [4., 4., 4.],
                                                 'position': [12., 0., 2.]}, second.id)
    return FeatureGraph([first, second, third])


class ExtrudeCoplanarFacesTest(unittest.TestCase):
    def test_native_canvas_faces_can_be_added_removed_and_reopened(self):
        fixture = flow.FusionModifyFlowTest()
        fixture.setUpClass()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        owner, manager = fixture.owner, fixture.owner.action_manager
        original = stock()
        manager.install_parametric_graph(original, reset_history=True)
        plotter = manager.plotter
        camera = plotter.camera
        camera.focal_point = (2., 0., 0.)
        camera.position = (2., 0., 70.)
        camera.up = (0., 1., 0.)
        camera.parallel_projection = True
        camera.parallel_scale = 15.
        plotter.reset_camera_clipping_range()
        plotter.show(auto_close=False)
        body = plotter.actors['main_part']
        original_opacity = body.GetProperty().GetOpacity()

        def click(point):
            plotter.renderer.SetWorldPoint(*point, 1.)
            plotter.renderer.WorldToDisplay()
            x, y = plotter.renderer.GetDisplayPoint()[:2]
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager.operation_scene_click()

        owner.open_extrude_command()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.operation.setCurrentIndex(dialog.operation.findData('new_body'))
        dialog.distance.setValue(2.)
        click((-6., 0., 2.))
        dialog.flush_preview()
        self.assertEqual(len(dialog.indices), 1)
        self.assertIsNotNone(dialog.result_shape, dialog.message.text())
        self.assertEqual(len(dialog.result_shape.solids()), 4)
        self.assertTrue(body.GetVisibility())
        self.assertLess(body.GetProperty().GetOpacity(), original_opacity)

        click((3., 0., 2.))
        dialog.flush_preview()
        selected = tuple(manager.profiles[i]['face_index'] for i in dialog.indices)
        self.assertEqual(len(selected), 2)
        self.assertEqual(len(dialog.result_shape.solids()), 5)
        self.assertAlmostEqual(dialog.result_shape.volume, 256.)
        click((12., 0., 4.))
        self.assertIn('same plane', dialog.message.text())
        self.assertEqual(tuple(manager.profiles[i]['face_index'] for i in dialog.indices), selected)
        self.assertIs(manager.parametric_graph, original)

        click((-6., 0., 2.))
        dialog.flush_preview()
        self.assertEqual(len(dialog.indices), 1)
        click((-6., 0., 2.))
        dialog.flush_preview()
        self.assertEqual(len(dialog.indices), 2)
        dialog.reject()
        self.assertAlmostEqual(body.GetProperty().GetOpacity(), original_opacity)
        self.assertIs(manager.parametric_graph, original)
        self.assertFalse(manager.graph_undo)

        owner.open_extrude_command()
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        dialog.operation.setCurrentIndex(dialog.operation.findData('new_body'))
        dialog.distance.setValue(2.)
        click((-6., 0., 2.))
        dialog.flush_preview()
        click((3., 0., 2.))
        dialog.flush_preview()
        with patch.object(QtWidgets.QMessageBox, 'warning') as warning:
            dialog.buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
            warning.assert_not_called()
        graph = manager.parametric_graph
        feature = graph.features[-1]
        self.assertEqual(len(feature.parameters['profile_faces']), 2)
        self.assertEqual(len(graph.latest_solid.solids()), 5)
        self.assertAlmostEqual(graph.latest_solid.volume, 256.)
        self.assertEqual(len(manager.graph_undo), 1)

        owner.edit_profile_operation(feature)
        dialog = owner.active_operation_dialog
        self.addCleanup(dispose_viewport_test_widget, dialog)
        self.assertEqual(len(dialog.indices), 2)
        self.assertAlmostEqual(dialog.result_shape.volume, 256.)
        dialog.reject()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), original.to_data())
