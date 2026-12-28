"""Russian closest-point control and count-specific relink for proper spline trims."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_rational_bspline_point_projection import (
    MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST,
    MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
    MULTI_RECTANGULAR_BSPLINE_OPENINGS,
)
import test_cylindrical_point_projection_panel as controls
from test_multi_opened_rectangular_rational_bspline_links import fixture,project
from test_rational_bspline_point_links import top


class MultiOpenedRectangularRationalBSplinePanelTest(TestCase):
    shell = controls.CylindricalPointPanelTest.shell
    choose = controls.CylindricalPointPanelTest.choose

    def assert_point(self, actual, expected):
        self.assertLess((cad.Vector(actual)-cad.Vector(expected)).length,2.e-8)

    def test_select_three_and_four_openings_and_switch_back_to_exact_closest_point(self):
        graph,_,datum,named,_,receiver,tri,quad,_ = fixture()
        owner,manager = self.shell(graph,receiver)
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel,session = owner.sketch_modifier_panel,manager.sketch_modifier
        for source,label,target,count,mode,phrase in (
            (datum,DATUM_PICK_ITEM,quad,4,MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,'четырьмя отверстиями'),
            (named,'mark',tri,3,MULTI_OPENED_RECTANGULAR_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST,'тремя отверстиями'),
        ):
            with self.subTest(count=count):
                self.choose(panel,source.id,label,target.id,top(graph,target))
                self.assertIn(phrase,panel.face.currentText())
                self.assertIn('обрезанной грани B-сплайна',panel.message.text())
                self.assertTrue(panel.apply_button.isEnabled())
                self.assertEqual(session.review[1]['direction_mode'],mode)
                self.assertEqual(session.review[1][MULTI_RECTANGULAR_BSPLINE_OPENINGS],count)
                _,expected = project(graph,source,target,**({} if label == DATUM_PICK_ITEM else {'point_name':label}))
                self.assert_point(session.review[-1],expected.points[0])
                self.assertTrue(all(not actor.GetPickable() for actor in session.markers))
                direction = panel.direction.mode
                direction.setCurrentIndex(direction.findData('axis'))
                self.assertFalse(panel.apply_button.isEnabled())
                self.assertFalse(session.markers)
                self.assertIn('ранее созданное конструкционное направление',panel.message.text())
                direction.setCurrentIndex(direction.findData('closest'))
                self.assertTrue(panel.apply_button.isEnabled())
                self.assertEqual(graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(session.markers)
        self.assertEqual(manager.history_edit_graph.to_data(),before)

    def test_repair_filters_a_different_hole_count_and_apply_undo_preserve_the_old_record(self):
        graph,_,datum,named,_,receiver,tri,quad,moving = fixture()
        link,expected = project(graph,datum,moving)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        graph.edit(moving.id,input_id=tri.id)
        self.assertTrue(lost_projections(graph,receiver.id))
        before = graph.to_data()
        owner,manager = self.shell(graph,receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel,session = owner.sketch_modifier_panel,manager.sketch_modifier
        self.assertEqual(panel.source.findData(named.id),-1)
        self.assertEqual(panel.target.findData(tri.id),-1)
        self.assertEqual(panel.target.findData(moving.id),-1)
        self.choose(panel,datum.id,DATUM_PICK_ITEM,quad.id,top(graph,quad))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertIn('четырьмя отверстиями',panel.face.currentText())
        self.assertIn('Новая точка',panel.message.text())
        self.assertEqual(session.review[1]['id'],link['id'])
        self.assert_point(session.review[-1],expected.points[0])
        self.assertEqual(graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        after = manager.history_edit_graph
        self.assertFalse(lost_projections(after,receiver.id))
        record, = after.feature_step(receiver.id).parameters['links']
        self.assertEqual((record['id'],record[MULTI_RECTANGULAR_BSPLINE_OPENINGS]),(link['id'],4))
        self.assert_point(after.results[receiver.id].linked_points[0],expected.points[0])
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),before)
        self.assertTrue(lost_projections(manager.history_edit_graph,receiver.id))
