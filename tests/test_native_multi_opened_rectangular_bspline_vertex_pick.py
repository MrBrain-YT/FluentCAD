"""Pick a solid vertex and distinguish a fourth opening from genuine material."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_rational_bspline_point_projection import MULTI_RECTANGULAR_BSPLINE_OPENINGS
from UI.model.sketch_round_vertex_projection import MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST,ROUND_VERTEX_FAMILY
from test_multi_opened_rectangular_bspline_vertex_links import FAMILY,fixture
import test_native_spherical_patch_pair_pick as native
from test_rational_bspline_point_links import top
from test_sketch_bezier_vertex_projection_links import vertex_index


class NativeMultiOpenedRectangularBSplineVertexPickTest(TestCase):
    setUp = native.NativeSphericalPatchPairPickTest.setUp
    click_world = native.NativeSphericalPatchPairPickTest.click_world
    cleanup_sketch = native.NativeSphericalPatchPairPickTest.cleanup_sketch

    def aim(self,position,scale):
        self.plotter.camera_position = position
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = scale
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)

    def test_native_vertex_projects_to_fourth_rim_only_when_the_opening_exists(self):
        original,surface,_,receiver,tri,quad,_,source,_,origin,_ = fixture(
            fourth=True,dimensions=(.65,.67,.8))
        keep = {source.id,source.input_id,receiver.id,receiver.input_id,tri.id,quad.id}
        graph = FeatureGraph([step for step in original.features if step.id in keep])
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        baseline = self.manager.history_edit_graph.to_data()

        self.aim([(-23.,-18.,24.),(0.,3.,0.),(0.,0.,1.)],8.5)
        self.assertTrue(self.owner.start_sketch_vertex_projection())
        panel = self.owner.sketch_modifier_panel
        session = panel.session
        panel.source.setCurrentIndex(panel.source.findData(source.id))
        QtTest.QTest.mouseClick(panel.pick_point,QtCore.Qt.LeftButton)
        self.assertEqual(session.point_pick.source,source.id)
        self.click_world(origin)
        index = vertex_index(graph,source,origin)
        self.assertEqual(panel.point.currentData(),index,panel.message.text())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)

        self.aim([(0.,3.,26.),(0.,3.,0.),(0.,1.,0.)],7.5)
        camera = self.plotter.camera_position
        fourth = cad.Vector(surface.Value(2.92,2.04).Coord())
        a,b = (cad.Vector(surface.Value(u,1.95).Coord()) for u in (2.62,3.22))
        edge = b-a
        ratio = (origin-a).dot(edge)/edge.dot(edge)
        self.assertLess(0.,ratio)
        self.assertLess(ratio,1.)
        rim = a+edge*ratio
        self.assertGreater((rim-fourth).length,.09)

        witnesses = []
        for target,count,result in ((tri,3,fourth),(quad,4,rim)):
            panel.target.setCurrentIndex(panel.target.findData(target.id))
            self.assertIsNone(panel.face.currentData())
            QtTest.QTest.mouseClick(panel.pick_face,QtCore.Qt.LeftButton)
            self.assertIsNotNone(session.face_pick.actor)
            self.click_world(fourth)
            if count == 4:
                self.assertIsNone(panel.face.currentData(),panel.message.text())
                self.assertFalse(panel.apply_button.isEnabled())
                self.assertIsNotNone(session.face_pick.actor)
                self.assertFalse(session.markers)
                self.click_world(surface.Value(3.08,.7).Coord())
            self.assertEqual(panel.face.currentData(),top(graph,target),panel.message.text())
            self.assertEqual(panel.point.currentData(),index)
            self.assertIn('тремя отверстиями' if count == 3 else 'четырьмя отверстиями',
                          panel.face.currentText())
            self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
            self.assertIsNone(session.face_pick.actor)
            self.assertTrue(session.markers)
            self.assertTrue(all(not actor.GetPickable() for actor in session.markers))
            link = session.review[1]
            self.assertEqual(link['direction_mode'],MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST)
            self.assertEqual(link[ROUND_VERTEX_FAMILY],FAMILY)
            self.assertEqual(link[MULTI_RECTANGULAR_BSPLINE_OPENINGS],count)
            self.assertEqual(link['target_face']['feature_id'],target.id)
            self.assertLess((cad.Vector(session.review[3])-result).length,2.e-8)
            self.assertEqual(self.plotter.camera_position,camera)
            self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
            witnesses.append(link['source_vertex'])

        self.assertEqual(*witnesses)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        applied = self.manager.history_edit_graph
        link, = applied.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['source_vertex'],witnesses[0])
        self.assertEqual(link['target_face']['feature_id'],quad.id)
        self.assertEqual(link[MULTI_RECTANGULAR_BSPLINE_OPENINGS],4)
        self.assertLess((applied.results[receiver.id].linked_points[0]-rim).length,2.e-8)
        self.assertTrue(self.manager._restore_constraint_change())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        self.assertFalse(self.manager._restore_constraint_change())
