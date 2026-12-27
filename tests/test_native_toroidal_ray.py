"""Real pointer picks the retained toroidal side while a live axis skips three earlier roots."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_rational_ray_recipes import TOROIDAL_RAY_RECIPE
from UI.model.sketch_toroidal_point_projection import TOROIDAL_POINT_REGION
import test_native_spherical_patch_pair_pick as native
from test_toroidal_point_projection_links import r,target_point
from test_toroidal_ray_links import design,support


class NativeToroidalRayTest(TestCase):
    setUp=native.NativeSphericalPatchPairPickTest.setUp
    click_world=native.NativeSphericalPatchPairPickTest.click_world
    cleanup_sketch=native.NativeSphericalPatchPairPickTest.cleanup_sketch

    def test_actual_torus_sector_preview_keeps_the_live_axis_and_fourth_station(self):
        graph,datum,receiver,targets,direction=design()
        target=targets[-1]
        retained={datum.id,receiver.id,receiver.input_id,target.id,direction.id}
        graph=FeatureGraph([step for step in graph.features if step.id in retained])
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position=[(1.,3.,55.),(1.,3.,0.),(0.,1.,0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale=16.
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
        axis=panel.direction
        axis.mode.setCurrentIndex(axis.mode.findData('axis'))
        reference=make_projection_direction(direction.id,'axis')
        axis.axis_choice.setCurrentIndex(axis.axis_choice.findData(reference))
        QtTest.QTest.mouseClick(panel.pick_face,QtCore.Qt.LeftButton)
        self.click_world(target_point(r,205.,35.))
        self.assertIsNone(panel.face.currentData())
        self.assertFalse(panel.apply_button.isEnabled())
        self.click_world(target_point(r,45.,30.))
        self.assertEqual(panel.face.currentData(),support(graph,target)[2],panel.message.text())
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertLess((cad.Vector(panel.session.review[3])-cad.Vector(13.,0.,0.)).length,2.e-8)
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        link,=self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'],TOROIDAL_RAY_RECIPE.mode(trimmed=True,named=False,axis=True))
        self.assertEqual(link[TOROIDAL_POINT_REGION],'bounded-both')
        self.assertEqual(link['direction_reference'],reference)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
