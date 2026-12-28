"""Russian point-projection review limits repair to the original chamfer."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.sketch_chamfered_bspline_point_projection import (
    CHAMFERED_BSPLINE_POINT_TRIM, CHAMFERED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,
    CHAMFERED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST,
)
from UI.model.sketch_lost_projections import lost_projections
from test_chamfered_rational_bspline_point_links import fixture, project
from UI.model.sketch_chamfered_bspline_ray import CHAMFERED_BSPLINE_RAY_DATUM, CHAMFERED_BSPLINE_RAY_NAMED
import test_cylindrical_point_projection_panel as controls
from test_rational_bspline_point_links import top


class ChamferedRationalBSplinePointPanelTest(TestCase):
    shell = controls.CylindricalPointPanelTest.shell
    choose = controls.CylindricalPointPanelTest.choose

    def assert_point(self, actual, expected):
        self.assertLess((cad.Vector(actual)-cad.Vector(expected)).length,2.e-8)

    def test_closest_and_literal_vector_reviews_support_both_source_kinds(self):
        graph,(original,_,_,_,_),(datum,named,_,receiver),(edge,inside,_) = fixture()
        owner, manager = self.shell(graph, receiver)
        initial = graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel, session = owner.sketch_modifier_panel, manager.sketch_modifier
        for source, label, mode, point in (
                (datum,DATUM_PICK_ITEM,CHAMFERED_RATIONAL_BSPLINE_DATUM_POINT_CLOSEST,edge),
                (named,'source',CHAMFERED_RATIONAL_BSPLINE_NAMED_POINT_CLOSEST,inside)):
            with self.subTest(mode=mode):
                self.choose(panel,source.id,label,original.id,top(graph,original))
                self.assertIn('со скошенным углом',panel.face.currentText())
                self.assertIn('Ближайшая точка на грани B-сплайна со скошенным углом',panel.message.text())
                self.assertTrue(panel.apply_button.isEnabled())
                self.assertEqual(session.review[1]['direction_mode'],mode)
                self.assertTrue(session.markers)
                self.assertTrue(all(not marker.GetPickable() for marker in session.markers))
                self.assert_point(session.review[-1],point)
                direction = panel.direction
                direction.mode.setCurrentIndex(direction.mode.findData('vector'))
                for field,value in zip(direction.components.values(),
                                       point-session.source_point(graph,source.id,label),strict=True):
                    field.setText(str(value))
                self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
                self.assertIn('Точка вдоль вектора',panel.message.text())
                self.assertEqual(session.review[1]['direction_mode'],
                                 CHAMFERED_BSPLINE_RAY_DATUM if label == DATUM_PICK_ITEM else CHAMFERED_BSPLINE_RAY_NAMED)
                self.assert_point(session.review[-1],point)
                for choice in ('axis','guide'):
                    direction.mode.setCurrentIndex(direction.mode.findData(choice))
                    self.assertFalse(panel.apply_button.isEnabled())
                    self.assertFalse(session.markers)
                direction.mode.setCurrentIndex(direction.mode.findData('closest'))
                self.assertTrue(panel.apply_button.isEnabled())
                self.assertEqual(graph.to_data(),initial)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(session.markers)
        self.assertEqual(manager.history_edit_graph.to_data(),initial)

    def test_repair_catalog_refuses_changed_chamfer_rectangle_and_new_opening(self):
        graph,(original,changed,rect,opened,moving),(datum,named,_,receiver),(edge,_,_) = fixture()
        link,_=project(graph,datum,moving)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        graph.edit(moving.id,input_id=changed.id)
        initial=graph.to_data()
        owner,manager=self.shell(graph,receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel,session=owner.sketch_modifier_panel,manager.sketch_modifier
        self.assertEqual(panel.source.findData(named.id),-1)
        for unavailable in (changed,rect,opened,moving):
            self.assertEqual(panel.target.findData(unavailable.id),-1)
        self.choose(panel,datum.id,DATUM_PICK_ITEM,original.id,top(graph,original))
        self.assertIn('со скошенным углом',panel.face.currentText())
        self.assertIn('Новая точка',panel.message.text())
        self.assertTrue(panel.apply_button.isEnabled())
        self.assertEqual(session.review[1][CHAMFERED_BSPLINE_POINT_TRIM],link[CHAMFERED_BSPLINE_POINT_TRIM])
        self.assert_point(session.review[-1],edge)
        self.assertEqual(graph.to_data(),initial)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        applied=manager.history_edit_graph
        self.assertFalse(lost_projections(applied,receiver.id))
        self.assert_point(applied.results[receiver.id].linked_points[0],edge)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),initial)
        self.assertTrue(lost_projections(manager.history_edit_graph,receiver.id))

    def test_literal_ray_repair_locks_source_and_rejects_replaced_diagonal(self):
        from UI.model.project_to_surface import make_chamfered_rational_bspline_ray_projection

        graph,(original,changed,rect,opened,moving),(datum,named,_,receiver),(edge,_,source) = fixture()
        link,_=make_chamfered_rational_bspline_ray_projection(
            datum.id,graph.results[datum.id],moving.id,graph.results[moving.id],top(graph,moving),
            graph.body_names[moving.id],vector=list(edge-source))
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        graph.edit(moving.id,input_id=changed.id)
        initial=graph.to_data()
        self.assertTrue(lost_projections(graph,receiver.id)[0].can_relink)
        owner,manager=self.shell(graph,receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel,session=owner.sketch_modifier_panel,manager.sketch_modifier
        self.assertEqual(panel.source.findData(named.id),-1)
        self.assertFalse(panel.source.isEnabled())
        self.assertIsNone(panel.direction)
        for unavailable in (changed,rect,opened,moving):
            self.assertEqual(panel.target.findData(unavailable.id),-1)
        self.choose(panel,datum.id,DATUM_PICK_ITEM,original.id,top(graph,original))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        replacement=session.review[1]
        self.assertEqual(replacement['direction_mode'],CHAMFERED_BSPLINE_RAY_DATUM)
        self.assertEqual(replacement['vector'],link['vector'])
        self.assertEqual(replacement[CHAMFERED_BSPLINE_POINT_TRIM],link[CHAMFERED_BSPLINE_POINT_TRIM])
        self.assert_point(session.review[-1],edge)
        self.assertEqual(graph.to_data(),initial)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        self.assertFalse(lost_projections(manager.history_edit_graph,receiver.id))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),initial)
