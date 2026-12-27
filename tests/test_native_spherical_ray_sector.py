"""Native point picking respects the sector while a forward ray uses its far root."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_rational_ray_recipes import SPHERICAL_RAY_RECIPE
import test_native_spherical_patch_pair_pick as native
from test_sketch_planar_datum_projection import point_params
from test_sketch_spherical_point_projection import geographic
from test_spherical_point_projection_links import design,face_index
from test_zz_sweep_native_guides import frozen


class NativeSphericalRaySectorTest(TestCase):
    setUp=native.NativeSphericalPatchPairPickTest.setUp
    click_world=native.NativeSphericalPatchPairPickTest.click_world
    cleanup_sketch=native.NativeSphericalPatchPairPickTest.cleanup_sketch

    def test_screen_side_must_exist_and_saved_ray_keeps_far_retained_root(self):
        graph,_,_,_,_,_,_,datum,_,receiver=design()
        selected={datum.id,receiver.id,receiver.input_id}
        sector=frozen('Нативный сферический сектор',cad.Solid.make_sphere(13.,cad.Plane.XY,-90.,90.,90.))
        steps=[step for step in graph.features if step.id in selected]
        graph=FeatureGraph([*steps[:-1],sector,steps[-1]])
        origin=geographic(cad.Plane.XY,25.,225.,0.)
        vector=-origin.normalized()
        expected=geographic(cad.Plane.XY,13.,45.,0.)
        graph.edit(datum.id,parameters=point_params(*origin))
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position=[(1.,1.,65.),(1.,1.,0.),(0.,1.,0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale=17.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        baseline=self.manager.history_edit_graph.to_data()
        with patch.object(self.owner.panel_inputs,'getItem',
                          side_effect=lambda _host,_title,_label,entries,*_: (entries[1],True)):
            self.assertTrue(self.owner.start_sketch_surface_projection())
        panel=self.owner.sketch_modifier_panel
        panel.source.setCurrentIndex(panel.source.findData(datum.id))
        panel.target.setCurrentIndex(panel.target.findData(sector.id))
        direction=panel.direction
        direction.mode.setCurrentIndex(direction.mode.findData('vector'))
        for axis,value in zip('XYZ',vector,strict=True):
            direction.components[axis].setText(format(value,'.16g'))
        QtTest.QTest.mouseClick(panel.pick_face,QtCore.Qt.LeftButton)
        self.click_world(geographic(cad.Plane.XY,11.,195.,15.))
        self.assertIsNone(panel.face.currentData())
        self.assertFalse(panel.apply_button.isEnabled())
        self.click_world(geographic(cad.Plane.XY,13.,35.,35.))
        self.assertEqual(panel.face.currentData(),face_index(graph,sector,cad.GeomType.SPHERE),panel.message.text())
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertLess((cad.Vector(panel.session.review[3])-expected).length,2.e-8)
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        link,=self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'],SPHERICAL_RAY_RECIPE.mode(trimmed=True,named=False,axis=False))
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
