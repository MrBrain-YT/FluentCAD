"""Native xcb Along Vector picks actual spline material and never clamps to a hole rim."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_rational_bspline_ray import RATIONAL_BSPLINE_RAY_TRIMMED_DATUM
import test_native_spherical_patch_pair_pick as native
from test_opened_rectangular_rational_bspline_links import fixture
from test_rational_bspline_point_links import top
from test_sketch_planar_datum_projection import point_params


class NativeRationalBSplineRayTest(TestCase):
    setUp=native.NativeSphericalPatchPairPickTest.setUp
    click_world=native.NativeSphericalPatchPairPickTest.click_world
    cleanup_sketch=native.NativeSphericalPatchPairPickTest.cleanup_sketch

    def test_native_pick_and_ray_direction_both_respect_the_hole(self):
        graph,surface,datum,receiver,_,target,_=fixture()
        selected={datum.id,receiver.id,receiver.input_id,target.id}
        graph=FeatureGraph([step for step in graph.features if step.id in selected])
        hole=cad.Vector(surface.Value(2.8,-.24).Coord())
        source=hole+cad.Vector(0,0,3)
        on_web=cad.Vector(surface.Value(3.3,.1).Coord())
        graph.edit(datum.id,parameters=point_params(*source))
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        plotter=self.plotter
        plotter.camera_position=[(0.,3.,26.),(0.,3.,0.),(0.,1.,0.)]
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale=7.5
        plotter.reset_camera_clipping_range()
        plotter.render()
        QtTest.QTest.qWait(125)
        baseline=self.manager.history_edit_graph.to_data()
        with patch.object(self.owner.panel_inputs,'getItem',
                          side_effect=lambda _host,_title,_label,entries,*_: (entries[1],True)):
            self.assertTrue(self.owner.start_sketch_surface_projection())
        panel=self.owner.sketch_modifier_panel
        panel.source.setCurrentIndex(panel.source.findData(datum.id))
        panel.target.setCurrentIndex(panel.target.findData(target.id))
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        QtTest.QTest.mouseClick(panel.pick_face,QtCore.Qt.LeftButton)
        self.click_world(hole)
        self.assertIsNone(panel.face.currentData())
        self.assertFalse(panel.apply_button.isEnabled())
        self.click_world(on_web)
        self.assertEqual(panel.face.currentData(),top(graph,target))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('Луч не пересекает',panel.message.text())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        for axis,value in zip('XYZ',on_web-source,strict=True):
            panel.direction.components[axis].setText(format(value,'.16g'))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertLess((cad.Vector(panel.session.review[3])-on_web).length,2.e-8)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        record,=self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(record['direction_mode'],RATIONAL_BSPLINE_RAY_TRIMMED_DATUM)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
