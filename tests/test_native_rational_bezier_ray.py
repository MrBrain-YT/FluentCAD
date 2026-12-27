"""Native Qt/VTK face picking cannot select the omitted part of a rational Bézier chart."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_rational_ray_recipes import BEZIER_RAY_RECIPE
import test_native_spherical_patch_pair_pick as native
from test_rational_bezier_ray_links import fixture
from test_rectangular_bezier_point_links import top_cap


class NativeRationalBezierRayTest(TestCase):
    setUp=native.NativeSphericalPatchPairPickTest.setUp
    click_world=native.NativeSphericalPatchPairPickTest.click_world
    cleanup_sketch=native.NativeSphericalPatchPairPickTest.cleanup_sketch

    def test_pick_trim_material_and_keep_live_axis_after_confirmation(self):
        graph,chart,datum,receiver,_,target,axis,point=fixture()
        retained={datum.id,receiver.id,receiver.input_id,target.id,axis.id}
        graph=FeatureGraph([step for step in graph.features if step.id in retained])
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position=[(6.,4.5,30.),(6.,4.5,0.),(0.,1.,0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale=8.5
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
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('axis'))
        reference=make_projection_direction(axis.id,'axis')
        panel.direction.axis_choice.setCurrentIndex(panel.direction.axis_choice.findData(reference))
        QtTest.QTest.mouseClick(panel.pick_face,QtCore.Qt.LeftButton)
        for uv in ((.12,.45),(.89,.55),(.54,.81)):
            self.click_world(chart.Value(*uv).Coord())
            self.assertIsNone(panel.face.currentData())
            self.assertFalse(panel.apply_button.isEnabled())
        self.click_world(point)
        self.assertEqual(panel.face.currentData(),top_cap(graph,target))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertLess((cad.Vector(panel.session.review[3])-point).length,2.e-8)
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        link,=self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'],BEZIER_RAY_RECIPE.mode(trimmed=True,named=False,axis=True))
        self.assertEqual(link['direction_reference'],reference)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
