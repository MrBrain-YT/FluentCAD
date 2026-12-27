"""Select native B-spline material using a linked construction-axis ray on xcb."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_rational_bspline_ray import RATIONAL_BSPLINE_RAY_AXIS_TRIMMED_DATUM
import test_native_spherical_patch_pair_pick as native
from test_rational_bspline_ray_axis_links import design
from test_rational_bspline_point_links import top


class NativeRationalBSplineRayAxisTest(TestCase):
    setUp=native.NativeSphericalPatchPairPickTest.setUp
    click_world=native.NativeSphericalPatchPairPickTest.click_world
    cleanup_sketch=native.NativeSphericalPatchPairPickTest.cleanup_sketch

    def test_real_axis_selector_and_face_pick_commit_the_saved_direction(self):
        graph,surface,datum,receiver,target,driver,_,expected=design()
        retained={datum.id,receiver.id,receiver.input_id,target.id,driver.id}
        graph=FeatureGraph([step for step in graph.features if step.id in retained])
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position=[(0.,3.,26.),(0.,3.,0.),(0.,1.,0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale=7.5
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        baseline=self.manager.history_edit_graph.to_data()
        with patch.object(self.owner.panel_inputs,'getItem',
                          side_effect=lambda _host,_title,_label,entries,*_: (entries[1],True)):
            self.assertTrue(self.owner.start_sketch_surface_projection())
        panel=self.owner.sketch_modifier_panel
        panel.source.setCurrentIndex(panel.source.findData(datum.id))
        panel.target.setCurrentIndex(panel.target.findData(target.id))
        direction=panel.direction
        direction.mode.setCurrentIndex(direction.mode.findData('axis'))
        reference=make_projection_direction(driver.id,'axis')
        axis_index=direction.axis_choice.findData(reference)
        self.assertGreater(axis_index,0)
        direction.axis_choice.setCurrentIndex(axis_index)
        QtTest.QTest.mouseClick(panel.pick_face,QtCore.Qt.LeftButton)
        self.click_world(surface.Value(2.8,-.24).Coord())
        self.assertIsNone(panel.face.currentData())
        self.assertFalse(panel.apply_button.isEnabled())
        self.click_world(expected)
        self.assertEqual(panel.face.currentData(),top(graph,target))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertLess((cad.Vector(panel.session.review[3])-expected).length,2.e-8)
        direction.axis_reverse.setChecked(True)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        direction.axis_reverse.setChecked(False)
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        saved,=self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'],RATIONAL_BSPLINE_RAY_AXIS_TRIMMED_DATUM)
        self.assertEqual(saved['direction_reference'],reference)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
