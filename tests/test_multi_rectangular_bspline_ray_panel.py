"""Russian authored rays and same-count relink on weighted trimmed B-splines."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_rational_bspline_ray import (
    MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_DATUM,MULTI_RECTANGULAR_BSPLINE_RAY_DATUM,RATIONAL_BSPLINE_RAY_OPENINGS,
)
import test_cylindrical_point_projection_panel as controls
from test_multi_opened_rectangular_rational_bspline_links import fixture
from test_multi_rectangular_bspline_ray_links import project
from test_rational_bspline_point_links import top
from test_sketch_planar_datum_projection import point_params
from test_sketch_planar_point_axis_direction import axis_definition


class MultiRectangularBSplineRayPanelTest(TestCase):
    shell = controls.CylindricalPointPanelTest.shell
    choose = controls.CylindricalPointPanelTest.choose

    def click(self, widget):
        QtTest.QTest.mouseClick(widget,QtCore.Qt.LeftButton)

    def verify_position(self,panel,expected):
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertLess((cad.Vector(panel.session.review[3])-expected).length,2.e-8)

    def test_explicit_and_construction_directions_preserve_material_hit_and_refuse_hole(self):
        graph,surface,datum,_,_,receiver,_,quad,_ = fixture()
        desired = cad.Vector(surface.Value(3.08,.7).Coord())
        origin = cad.Vector(surface.Value(4.9,-.85).Coord())+cad.Vector(0,0,3.)
        graph.edit(datum.id,parameters=point_params(*origin))
        axis = Feature.create('Live projection axis','datum_axis',axis_definition(*(desired-origin)))
        graph = graph.inserting(len(graph.features)-1,[axis])
        owner,manager = self.shell(graph,receiver)
        before = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel = owner.sketch_modifier_panel
        session = panel.session
        self.choose(panel,datum.id,DATUM_PICK_ITEM,quad.id,top(graph,quad))
        self.assertTrue(panel.apply_button.isEnabled())
        direction = panel.direction
        direction.mode.setCurrentIndex(direction.mode.findData('vector'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(session.markers)
        self.assertIn('Луч не пересекает',panel.message.text())
        for component,value in zip('XYZ',desired-origin,strict=True):
            direction.components[component].setText(format(value,'.16g'))
        self.verify_position(panel,desired)
        self.assertIn('вдоль вектора на обрезанной грани',panel.message.text())
        self.assertEqual(session.review[1]['direction_mode'],MULTI_RECTANGULAR_BSPLINE_RAY_DATUM)
        self.assertEqual(session.review[1][RATIONAL_BSPLINE_RAY_OPENINGS],4)
        self.click(direction.flip)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertFalse(session.markers)
        self.click(direction.flip)
        self.verify_position(panel,desired)
        self.assertEqual(manager.history_edit_graph.to_data(),before)

        direction.mode.setCurrentIndex(direction.mode.findData('axis'))
        self.assertFalse(panel.apply_button.isEnabled())
        ref = make_projection_direction(axis.id,'axis')
        idx = direction.axis_choice.findData(ref)
        self.assertGreaterEqual(idx,0)
        direction.axis_choice.setCurrentIndex(idx)
        self.verify_position(panel,desired)
        self.assertIn('по направлению построения на обрезанной грани',panel.message.text())
        self.assertEqual(session.review[1]['direction_mode'],MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_DATUM)
        self.assertEqual(session.review[1]['direction_reference'],ref)
        direction.axis_reverse.setChecked(True)
        self.assertFalse(panel.apply_button.isEnabled())
        direction.axis_reverse.setChecked(False)
        self.verify_position(panel,desired)
        self.click(panel.apply_button)
        record, = manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(record['direction_mode'],MULTI_RECTANGULAR_BSPLINE_RAY_AXIS_DATUM)
        self.assertEqual(record['direction_reference'],ref)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),before)

    def test_repair_keeps_original_ray_and_excludes_support_with_different_count(self):
        graph,surface,datum,named,_,receiver,tri,quad,moving = fixture()
        expected = cad.Vector(surface.Value(3.08,.7).Coord())
        graph.edit(datum.id,parameters=point_params(*(expected+cad.Vector(0,0,3.))))
        record,_ = project(graph,datum,moving,vector=(0.,0.,-1.))
        graph.edit(receiver.id,parameters={'entities':[],'links':[record]})
        graph.edit(moving.id,input_id=tri.id)
        self.assertTrue(lost_projections(graph,receiver.id))
        before = graph.to_data()
        owner,manager = self.shell(graph,receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=record['id']))
        panel = owner.sketch_modifier_panel
        self.assertEqual(panel.source.findData(named.id),-1)
        self.assertEqual(panel.target.findData(tri.id),-1)
        self.assertEqual(panel.target.findData(moving.id),-1)
        self.choose(panel,datum.id,DATUM_PICK_ITEM,quad.id,top(graph,quad))
        self.assertFalse(panel.source.isEnabled())
        self.assertIn('четырьмя отверстиями',panel.face.currentText())
        self.verify_position(panel,expected)
        self.assertEqual(panel.session.review[1]['vector'],record['vector'])
        self.assertEqual(panel.session.review[1]['id'],record['id'])
        self.click(panel.apply_button)
        after = manager.history_edit_graph
        self.assertFalse(lost_projections(after,receiver.id))
        saved, = after.feature_step(receiver.id).parameters['links']
        self.assertEqual((saved['direction_mode'],saved['vector'],saved[RATIONAL_BSPLINE_RAY_OPENINGS]),
                         (record['direction_mode'],record['vector'],4))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),before)
