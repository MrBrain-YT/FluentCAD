"""Actual top-down clicks distinguish native openings from a real material seam."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_rational_bspline_point_projection import (
    MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,MULTI_RECTANGULAR_BSPLINE_OPENINGS,
)
from test_multi_opened_rectangular_rational_bspline_links import fixture,project
from test_multi_opened_rectangular_rational_bspline_projection import HOLES
import test_native_spherical_patch_pair_pick as native
from test_rational_bspline_point_links import top
from test_sketch_planar_datum_projection import point_params
from test_sketch_rational_bspline_point_projection import normal_query


class NativeMultiOpenedRectangularBSplinePickTest(TestCase):
    setUp = native.NativeSphericalPatchPairPickTest.setUp
    click_world = native.NativeSphericalPatchPairPickTest.click_world
    cleanup_sketch = native.NativeSphericalPatchPairPickTest.cleanup_sketch

    def prove_mouse(self, count):
        complete,surface,datum,_,plane,receiver,tri,quad,_ = fixture()
        target = tri if count == 3 else quad
        keep = {target.id,datum.id,plane.id,receiver.id}
        graph = FeatureGraph([step for step in complete.features if step.id in keep])
        uv = (3.08,.7)
        expected,query = normal_query(surface,uv,.24)
        graph.edit(datum.id,parameters=point_params(*query))
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        plotter = self.plotter
        plotter.camera_position = [(0.,3.,26.),(0.,3.,0.),(0.,1.,0.)]
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 7.5
        plotter.reset_camera_clipping_range()
        plotter.render()
        QtTest.QTest.qWait(120)
        camera = plotter.camera_position
        original = self.manager.history_edit_graph.to_data()

        with patch.object(self.owner.panel_inputs,'getItem',
                          side_effect=lambda _host,_title,_label,entries,*_: (entries[1],True)):
            self.assertTrue(self.owner.start_sketch_surface_projection())
        panel = self.owner.sketch_modifier_panel
        session = panel.session
        panel.source.setCurrentIndex(panel.source.findData(datum.id))
        panel.target.setCurrentIndex(panel.target.findData(target.id))
        QtTest.QTest.mouseClick(panel.pick_face,QtCore.Qt.LeftButton)
        self.assertIsNotNone(session.face_pick.actor)

        for sample in (
            *((.5*(u0+u1),.5*(v0+v1)) for u0,u1,v0,v1 in HOLES[:count]),
            (2.12,.6), (4.8,2.77),
        ):
            with self.subTest(count=count,uv=sample):
                self.click_world(surface.Value(*sample).Coord())
                self.assertIsNone(panel.face.currentData(),panel.message.text())
                self.assertIsNotNone(session.face_pick.actor)
                self.assertFalse(panel.apply_button.isEnabled())
                self.assertFalse(session.markers)
        self.assertEqual(self.manager.history_edit_graph.to_data(),original)

        # This is material even though two extended hole sides meet here.
        self.click_world(surface.Value(*uv).Coord())
        self.assertEqual(panel.face.currentData(),top(graph,target),panel.message.text())
        self.assertIn('тремя отверстиями' if count == 3 else 'четырьмя отверстиями',panel.face.currentText())
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertIsNone(session.face_pick.actor)
        self.assertTrue(all(not actor.GetPickable() for actor in session.markers))
        self.assertEqual(plotter.camera_position,camera)
        exact,geometry = project(graph,datum,target)
        self.assertLess((cad.Vector(session.review[3])-expected).length,2.e-8)
        self.assertLess((geometry.points[0]-expected).length,2.e-8)
        self.assertEqual(session.review[1][MULTI_RECTANGULAR_BSPLINE_OPENINGS],count)
        self.assertEqual(session.review[1]['target_face'],exact['target_face'])
        self.assertEqual(self.manager.history_edit_graph.to_data(),original)

        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        after = self.manager.history_edit_graph
        link, = after.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['direction_mode'],MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST)
        self.assertEqual(link[MULTI_RECTANGULAR_BSPLINE_OPENINGS],count)
        self.assertLess((after.results[receiver.id].linked_points[0]-expected).length,2.e-8)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(session.markers)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),original)
        self.assertFalse(self.manager.undo_solid())

    def test_native_three_hole_subtrim_pointer(self):
        self.prove_mouse(3)

    def test_native_four_hole_subtrim_pointer(self):
        self.prove_mouse(4)
