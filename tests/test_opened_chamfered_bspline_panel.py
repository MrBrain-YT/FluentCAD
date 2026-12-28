"""Russian review distinguishes both native cut boundaries and locks repair."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.sketch_chamfered_bspline_point_projection import (
    OPENED_CHAMFERED_BSPLINE_TRIM, OPENED_CHAMFERED_BSPLINE_DATUM_POINT_CLOSEST,
)
from UI.model.sketch_chamfered_bspline_ray import OPENED_CHAMFERED_BSPLINE_RAY_DATUM
from UI.model.sketch_lost_projections import lost_projections
from test_cylindrical_point_projection_panel import CylindricalPointPanelTest as _Fixture
from test_opened_chamfered_bspline_links import fixture, project
from test_rational_bspline_point_links import top
from test_sketch_planar_datum_projection import point_params
from test_sketch_rational_bspline_point_projection import chart


class OpenedChamferedBSplinePanelTest(TestCase):
    shell=_Fixture.shell
    choose=_Fixture.choose

    def vector(self,panel,vector):
        for field,value in zip(panel.direction.components.values(),vector,strict=True):
            field.setText(str(value))

    def test_closest_review_and_aimed_ray_never_snap_after_either_miss(self):
        graph,(original,_,_,_,_),(datum,_,_,_,_,_,receiver),(wall,_,_) = fixture()
        # A clearly transverse starting pose tests physical no-hit, not
        # rejection of a near-tangent direction before intersection.
        origin=wall+cad.Vector(0,0,4.2)
        graph.edit(datum.id,parameters=point_params(*origin))
        owner,manager=self.shell(graph,receiver)
        initial=graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel,session=owner.sketch_modifier_panel,manager.sketch_modifier
        self.choose(panel,datum.id,DATUM_PICK_ITEM,original.id,top(graph,original))
        self.assertIn('со скошенным углом и отверстием',panel.face.currentText())
        self.assertIn('Ближайшая точка',panel.message.text())
        self.assertEqual(session.review[1]['direction_mode'],OPENED_CHAMFERED_BSPLINE_DATUM_POINT_CLOSEST)
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.vector(panel,wall-origin)
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertIn('Точка вдоль вектора',panel.message.text())
        self.assertEqual(session.review[1]['direction_mode'],OPENED_CHAMFERED_BSPLINE_RAY_DATUM)
        for uv in ((3.05,.08),(5.4,2.1)):
            with self.subTest(uv=uv):
                self.vector(panel,cad.Vector(chart().Value(*uv).Coord())-origin)
                self.assertIn('Луч не пересекает',panel.message.text())
                self.assertFalse(panel.apply_button.isEnabled())
                self.assertFalse(session.markers)
        self.vector(panel,wall-origin)
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertTrue(session.markers)
        self.assertTrue(all(not marker.GetPickable() for marker in session.markers))
        self.assertEqual(graph.to_data(),initial)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertEqual(manager.history_edit_graph.to_data(),initial)
        self.assertFalse(session.markers)

    def test_directed_repair_catalogue_rejects_each_independent_boundary_change(self):
        graph,(original,shifted,beveled,no_hole,moving),(datum,_,_,_,_,_,receiver),(wall,origin,_) = fixture()
        link,_=project(graph,datum,moving,vector=wall-origin)
        graph.edit(receiver.id,parameters={'entities':[],'links':[link]})
        graph.edit(moving.id,input_id=shifted.id)
        self.assertTrue(lost_projections(graph,receiver.id)[0].can_relink)
        initial=graph.to_data()
        owner,manager=self.shell(graph,receiver)
        self.assertTrue(owner.start_sketch_surface_projection(repair_id=link['id']))
        panel,session=owner.sketch_modifier_panel,manager.sketch_modifier
        self.assertFalse(panel.source.isEnabled())
        self.assertIsNone(panel.direction)
        for wrong in (shifted,beveled,no_hole,moving):
            self.assertEqual(panel.target.findData(wrong.id),-1)
        self.choose(panel,datum.id,DATUM_PICK_ITEM,original.id,top(graph,original))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        replacement=session.review[1]
        for field in ('id','source_id','vector',OPENED_CHAMFERED_BSPLINE_TRIM):
            self.assertEqual(replacement[field],link[field])
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        self.assertFalse(lost_projections(manager.history_edit_graph,receiver.id))
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),initial)


del _Fixture
