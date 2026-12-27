"""Native X11 point ray picks a genuine mixed-trim cap, not its hole or bevel."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtTest

import test_native_spherical_patch_pair_pick as native
from UI.model.sketch_planar_native_ray import PLANAR_NATIVE_RAY_REGION
from test_planar_native_ray_links import design, support_args
from test_sketch_planar_datum_projection import point_params


class NativeMixedPlanarRayTest(TestCase):
    setUp = native.NativeSphericalPatchPairPickTest.setUp
    cleanup_sketch = native.NativeSphericalPatchPairPickTest.cleanup_sketch
    click_world = native.NativeSphericalPatchPairPickTest.click_world

    def test_rounded_end_and_open_hole_remain_distinct_under_reverse_cancel_and_apply(self):
        graph, _, receiver, datum, _, target, axis = design()
        graph.edit(datum.id, parameters=point_params(-4.8, 0.))
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position = [(0.2, 0.1, 37.), (0., 0., 0.), (0., 1., 0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 9.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        baseline = self.manager.history_edit_graph.to_data()
        with patch.object(self.owner.panel_inputs, 'getItem',
                          side_effect=lambda _host, _title, _label, choices, *_: (choices[1], True)):
            self.assertTrue(self.owner.start_sketch_surface_projection())
        panel = self.owner.sketch_modifier_panel
        panel.source.setCurrentIndex(panel.source.findData(datum.id))
        panel.target.setCurrentIndex(panel.target.findData(target.id))
        widget = panel.direction
        widget.mode.setCurrentIndex(widget.mode.findData('axis'))
        axis_row = next(i for i in range(widget.axis_choice.count())
                        if (choice := widget.axis_choice.itemData(i)) and choice['feature_id'] == axis.id)
        widget.axis_choice.setCurrentIndex(axis_row)
        panel.pick_face.click()
        self.click_world((1., 0., 0.))
        self.assertIsNone(panel.face.currentData())
        self.assertFalse(panel.apply_button.isEnabled())
        self.click_world((-4.8, 0., 0.))
        self.assertEqual(panel.face.currentData(), support_args(graph, target)[2])
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        self.assertLess((cad.Vector(panel.session.review[3])-cad.Vector(-4.8, 0., 0.)).length, 2.e-8)
        self.assertIn(PLANAR_NATIVE_RAY_REGION, panel.session.review[1])
        widget.axis_reverse.setChecked(True)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        widget.axis_reverse.setChecked(False)
        self.assertTrue(panel.apply_button.isEnabled(), panel.message.text())
        panel.apply_button.click()
        result, = self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertIn(PLANAR_NATIVE_RAY_REGION, result)
        self.assertEqual(result['direction_reference']['feature_id'], axis.id)
        panel.done_button.click()
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
