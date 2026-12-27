"""The native vertex projection command sees the holes, not their display envelope."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_round_vertex_projection import OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST,ROUND_VERTEX_FAMILY
import test_native_spherical_patch_pair_pick as native
from test_multi_opened_rational_bspline_point_projection import HOLES
from test_opened_rational_bspline_vertex_links import fixture,project
from test_rational_bspline_point_links import top


class NativeOpenedRationalBSplineVertexPickTest(TestCase):
    setUp=native.NativeSphericalPatchPairPickTest.setUp
    click_world=native.NativeSphericalPatchPairPickTest.click_world
    cleanup_sketch=native.NativeSphericalPatchPairPickTest.cleanup_sketch

    def test_real_vertex_command_cannot_pick_inside_hole_and_keeps_verified_body_frame(self):
        complete,surface,receiver,_,_,target,_,vertex,index,_,_=fixture()
        ids={receiver.id,receiver.input_id,target.id,vertex.id,vertex.input_id}
        graph=FeatureGraph([step for step in complete.features if step.id in ids])
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position=[(0.,3.,26.),(0.,3.,0.),(0.,1.,0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale=7.5
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        baseline=self.manager.history_edit_graph.to_data()
        action=self.owner.command_actions['project_vertex_surface']
        self.assertIn('вершину',action.text().lower())
        action.trigger()
        panel=self.owner.sketch_modifier_panel
        session=panel.session
        panel.source.setCurrentIndex(panel.source.findData(vertex.id))
        combo_index=panel.point.findData(index)
        self.assertGreaterEqual(combo_index,0)
        panel.point.setCurrentIndex(combo_index)
        panel.target.setCurrentIndex(panel.target.findData(target.id))
        QtTest.QTest.mouseClick(panel.pick_face,QtCore.Qt.LeftButton)
        for a,b,c,d in HOLES:
            self.click_world(surface.Value((a+b)*.5,(c+d)*.5).Coord())
            self.assertIsNone(panel.face.currentData())
            self.assertFalse(panel.apply_button.isEnabled())
        self.click_world(surface.Value(3.3,-.7).Coord())
        self.assertEqual(panel.face.currentData(),top(graph,target),panel.message.text())
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        expected,witness=project(graph,vertex,index,target,family='rational-bspline-multiple-openings')
        self.assertLess((cad.Vector(session.review[3])-witness.points[0]).length,2.e-8)
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        saved,=self.manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved['direction_mode'],OPENED_RATIONAL_BSPLINE_VERTEX_CLOSEST)
        self.assertEqual(saved[ROUND_VERTEX_FAMILY],expected[ROUND_VERTEX_FAMILY])
        self.assertEqual(saved['source_vertex'],expected['source_vertex'])
        self.assertTrue(self.manager._restore_constraint_change())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
