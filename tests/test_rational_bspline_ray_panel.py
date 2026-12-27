"""The Russian Along Vector control is not silently replaced with Closest Point."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.sketch_rational_bspline_ray import RATIONAL_BSPLINE_RAY_TRIMMED_DATUM
import test_cylindrical_point_projection_panel as controls
from test_opened_rectangular_rational_bspline_links import fixture
from test_rational_bspline_point_links import top
from test_sketch_planar_datum_projection import point_params


class RationalBSplineRayPanelTest(TestCase):
    def test_holed_preview_rejects_vertical_ray_and_accepts_explicit_oblique_ray(self):
        graph,surface,datum,receiver,_,target,_=fixture()
        origin=cad.Vector(surface.Value(2.8,-.24).Coord())+cad.Vector(0.,0.,3.)
        expected=cad.Vector(surface.Value(3.3,.1).Coord())
        graph.edit(datum.id,parameters=point_params(*origin))
        owner,manager=controls.CylindricalPointPanelTest.shell(self,graph,receiver)
        baseline=manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel=owner.sketch_modifier_panel
        controls.CylindricalPointPanelTest.choose(self,panel,datum.id,DATUM_PICK_ITEM,target.id,top(graph,target))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        panel.direction.mode.setCurrentIndex(panel.direction.mode.findData('vector'))
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertIn('Луч не пересекает',panel.message.text())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
        for axis,value in zip('XYZ',expected-origin,strict=True):
            panel.direction.components[axis].setText(format(value,'.16g'))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertLess((cad.Vector(panel.session.review[3])-expected).length,2.e-8)
        QtTest.QTest.mouseClick(panel.direction.flip,QtCore.Qt.LeftButton)
        self.assertFalse(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.direction.flip,QtCore.Qt.LeftButton)
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        repaired=manager.history_edit_graph
        record,=repaired.feature_step(receiver.id).parameters['links']
        self.assertEqual(record['direction_mode'],RATIONAL_BSPLINE_RAY_TRIMMED_DATUM)
        self.assertLess((repaired.results[receiver.id].linked_points[0]-expected).length,2.e-8)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
