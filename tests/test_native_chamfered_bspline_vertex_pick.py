"""Actual solid-vertex and chamfer clicks preserve both finite references."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.model.feature_graph import FeatureGraph
from UI.model.sketch_chamfered_bspline_point_projection import CHAMFERED_BSPLINE_POINT_TRIM
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_round_vertex_projection import CHAMFERED_RATIONAL_BSPLINE_VERTEX_CLOSEST, ROUND_VERTEX_FAMILY
from test_chamfered_bspline_vertex_links import FAMILY, fixture, project
import test_native_chamfered_rational_bspline_point_pick as native
from test_rational_bspline_point_links import top


class NativeChamferedBSplineVertexPickTest(TestCase):
    setUp = native.NativeChamferedRationalBSplinePointPickTest.setUp
    cleanup_sketch = native.NativeChamferedRationalBSplinePointPickTest.cleanup_sketch
    click_world = native.NativeChamferedRationalBSplinePointPickTest.click_world
    install = native.NativeChamferedRationalBSplinePointPickTest.install
    pick_uv = native.NativeChamferedRationalBSplinePointPickTest.pick_uv
    assert_removed_corner = native.NativeChamferedRationalBSplinePointPickTest.assert_removed_corner
    verify_selected_face = native.NativeChamferedRationalBSplinePointPickTest.verify_selected_face

    def aim(self,position,scale):
        self.plotter.camera_position=position
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale=scale
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)

    def arm_face(self,panel,session,target):
        index=panel.target.findData(target.id)
        self.assertGreater(index,0)
        panel.target.setCurrentIndex(index)
        self.assertIsNone(panel.face.currentData())
        QtTest.QTest.mouseClick(panel.pick_face,QtCore.Qt.LeftButton)
        self.assertIsNotNone(session.face_pick.actor)

    def test_native_vertex_remains_the_source_when_pick_hits_far_from_metric_foot(self):
        full,(target,_,_,_,_),(body,source,vertex,plane,receiver),(foot,origin) = fixture()
        keep={target.id,body.id,source.id,plane.id,receiver.id}
        graph=FeatureGraph([step for step in full.features if step.id in keep])
        baseline=self.install(graph,receiver)
        self.aim([(-16.,-12.,18.),(1.,3.,0.),(0.,0.,1.)],6.1)
        self.assertTrue(self.owner.start_sketch_vertex_projection())
        panel=self.owner.sketch_modifier_panel
        session=panel.session
        panel.source.setCurrentIndex(panel.source.findData(source.id))
        QtTest.QTest.mouseClick(panel.pick_point,QtCore.Qt.LeftButton)
        self.assertEqual(session.point_pick.source,source.id)
        self.click_world(origin)
        self.assertEqual(panel.point.currentData(),vertex,panel.message.text())
        self.aim([(0.,3.,26.),(0.,3.,0.),(0.,1.,0.)],7.)
        self.arm_face(panel,session,target)
        self.assert_removed_corner(panel,session,baseline)
        link=self.verify_selected_face(graph,target,panel,session,foot)
        exact,_=project(graph,source,vertex,target)
        self.assertEqual(link['direction_mode'],CHAMFERED_RATIONAL_BSPLINE_VERTEX_CLOSEST)
        self.assertEqual(link[ROUND_VERTEX_FAMILY],FAMILY)
        self.assertEqual(link['source_vertex'],exact['source_vertex'])
        self.assertEqual(link[CHAMFERED_BSPLINE_POINT_TRIM],exact[CHAMFERED_BSPLINE_POINT_TRIM])
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        applied=self.manager.history_edit_graph
        self.assertLess((cad.Vector(applied.results[receiver.id].linked_points[0])-foot).length,2.e-8)
        self.assertFalse(lost_projections(applied,receiver.id))
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)

    def test_repair_keeps_original_vertex_locked_and_rejects_replaced_diagonal(self):
        full,(original,changed,_,_,moving),(body,source,vertex,plane,receiver),(foot,_) = fixture()
        keep={original.id,changed.id,moving.id,body.id,source.id,plane.id,receiver.id}
        graph=FeatureGraph([step for step in full.features if step.id in keep])
        record,_=project(graph,source,vertex,moving)
        graph.edit(receiver.id,parameters={'entities':[],'links':[record]})
        graph.edit(moving.id,input_id=changed.id)
        baseline=self.install(graph,receiver)
        self.assertTrue(self.owner.start_sketch_surface_projection(repair_id=record['id']))
        panel=self.owner.sketch_modifier_panel
        session=panel.session
        self.assertFalse(panel.source.isEnabled())
        self.assertFalse(panel.point.isEnabled())
        self.assertEqual(panel.source.currentData(),source.id)
        self.assertEqual(panel.point.currentData(),vertex)
        for unavailable in (changed,moving):
            self.assertEqual(panel.target.findData(unavailable.id),-1)
        self.arm_face(panel,session,original)
        self.assert_removed_corner(panel,session,baseline)
        repaired=self.verify_selected_face(graph,original,panel,session,foot)
        self.assertEqual(repaired['id'],record['id'])
        self.assertEqual(repaired['source_vertex'],record['source_vertex'])
        self.assertEqual(repaired[CHAMFERED_BSPLINE_POINT_TRIM],record[CHAMFERED_BSPLINE_POINT_TRIM])
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        self.assertFalse(lost_projections(self.manager.history_edit_graph,receiver.id))
        self.assertTrue(self.manager._restore_constraint_change())
        self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        self.assertTrue(lost_projections(self.manager.history_edit_graph,receiver.id))
