"""The Russian direction chooser accepts an actual saved construction axis."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore,QtTest

from UI.main.sketch_point_surface_panel import DATUM_PICK_ITEM
from UI.model.sketch_projection_direction import make_projection_direction
from UI.model.sketch_rational_bspline_ray import RATIONAL_BSPLINE_RAY_AXIS_TRIMMED_DATUM
import test_cylindrical_point_projection_panel as controls
from test_rational_bspline_ray_axis_links import design
from test_rational_bspline_point_links import top


class RationalBSplineRayAxisPanelTest(TestCase):
    def test_selector_keeps_axis_reference_and_refuses_reverse_without_changing_document(self):
        graph,_,datum,receiver,target,driver,_,expected=design()
        owner,manager=controls.CylindricalPointPanelTest.shell(self,graph,receiver)
        baseline=manager.history_edit_graph.to_data()
        self.assertTrue(owner.start_sketch_surface_projection())
        panel=owner.sketch_modifier_panel
        controls.CylindricalPointPanelTest.choose(self,panel,datum.id,DATUM_PICK_ITEM,target.id,top(graph,target))
        direction=panel.direction
        direction.mode.setCurrentIndex(direction.mode.findData('axis'))
        self.assertFalse(panel.apply_button.isEnabled())
        reference=make_projection_direction(driver.id,'axis')
        direction.axis_choice.setCurrentIndex(direction.axis_choice.findData(reference))
        self.assertTrue(panel.apply_button.isEnabled(),panel.message.text())
        self.assertIn('по направлению построения',panel.message.text())
        self.assertLess((cad.Vector(panel.session.review[3])-expected).length,2.e-8)
        direction.axis_reverse.setChecked(True)
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
        direction.axis_reverse.setChecked(False)
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        bound,=manager.history_edit_graph.feature_step(receiver.id).parameters['links']
        self.assertEqual(bound['direction_mode'],RATIONAL_BSPLINE_RAY_AXIS_TRIMMED_DATUM)
        self.assertEqual(bound['direction_reference'],reference)
        self.assertTrue(manager._restore_constraint_change())
        self.assertEqual(manager.history_edit_graph.to_data(),baseline)
