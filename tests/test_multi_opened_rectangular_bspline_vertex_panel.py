"""Russian solid vertex projection preserves the original hole count on repair."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_rational_bspline_point_projection import MULTI_RECTANGULAR_BSPLINE_OPENINGS
from UI.model.sketch_round_vertex_projection import MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST
import test_cylindrical_point_projection_panel as controls
from test_multi_opened_rectangular_bspline_vertex_links import fixture,project
from test_rational_bspline_point_links import top


class MultiOpenedRectangularBSplineVertexPanelTest(TestCase):
    shell = controls.CylindricalPointPanelTest.shell
    choose = controls.CylindricalPointPanelTest.choose

    def test_vertex_authoring_selects_each_supported_proper_trim(self):
        graph,_,_,receiver,tri,quad,_,source,index,_,_ = fixture()
        owner,manager = self.shell(graph,receiver)
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_vertex_projection())
        panel = owner.sketch_modifier_panel
        for count,target,phrase in ((3,tri,'тремя отверстиями'),(4,quad,'четырьмя отверстиями')):
            with self.subTest(count=count):
                self.choose(panel,source.id,index,target.id,top(graph,target))
                self.assertIn(phrase,panel.face.currentText())
                self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
                self.assertEqual(panel.session.review[1]['direction_mode'],MULTI_OPENED_RECTANGULAR_BSPLINE_VERTEX_CLOSEST)
                self.assertEqual(panel.session.review[1][MULTI_RECTANGULAR_BSPLINE_OPENINGS],count)
                _,exact = project(graph,source,index,target)
                self.assertLess((cad.Vector(panel.session.review[3])-exact.points[0]).length,2.e-8)
                self.assertEqual(manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertEqual(manager.history_edit_graph.to_data(),before)

    def test_vertex_target_repair_locks_source_and_rejects_three_holes_for_four(self):
        graph,_,_,receiver,tri,quad,moving,source,index,_,_ = fixture()
        original,geometry = project(graph,source,index,moving)
        graph.edit(receiver.id,parameters={'entities':[],'links':[original]})
        graph.edit(moving.id,input_id=tri.id)
        self.assertTrue(lost_projections(graph,receiver.id))
        before = graph.to_data()
        owner,manager = self.shell(graph,receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=original['id']))
        panel = owner.sketch_modifier_panel
        self.assertFalse(panel.source.isEnabled())
        self.assertFalse(panel.point.isEnabled())
        self.assertEqual(panel.source.currentData(),source.id)
        self.assertEqual(panel.point.currentData(),index)
        self.assertEqual(panel.target.findData(tri.id),-1)
        self.assertEqual(panel.target.findData(moving.id),-1)
        for combo,value in ((panel.target,quad.id),(panel.face,top(graph,quad))):
            i = combo.findData(value)
            self.assertGreater(i,0)
            combo.setCurrentIndex(i)
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertIn('четырьмя отверстиями',panel.face.currentText())
        self.assertEqual(panel.session.review[1]['source_vertex'],original['source_vertex'])
        self.assertLess((cad.Vector(panel.session.review[-1])-geometry.points[0]).length,2.e-8)
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        self.assertFalse(lost_projections(manager.history_edit_graph,receiver.id))
        saved, = manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual((saved['id'],saved[MULTI_RECTANGULAR_BSPLINE_OPENINGS]),(original['id'],4))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),before)
