"""The Russian Form editor previews reciprocal local supports before a crossing."""
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtWidgets

from UI.main.form_shared_box_dialog import open_shared_form_box
from UI.model.form_shared_box import shared_local_crease_records
from test_shared_box_crossed_local_creases import design
import test_shared_box_parallel_crease_panel as helpers


class CrossedLocalCreasePanelTest(TestCase):
    setUp=helpers.SharedBoxParallelCreasePanelTest.setUp
    install=helpers.SharedBoxParallelCreasePanelTest.install

    def test_create_crossing_from_neutral_carrier_and_reopen_both_named_axes(self):
        _,_,initial,expected=design()
        feature,baseline=self.install(initial)

        def drive(_,dialog):
            direction=dialog.findChild(QtWidgets.QComboBox,'sharedFormSelection')
            direction.setCurrentIndex(direction.findData('v_loop'))
            rows=dialog.findChild(QtWidgets.QComboBox,'sharedFormRow')
            points=dialog.findChild(QtWidgets.QComboBox,'sharedFormPoint')
            add=dialog.findChild(QtWidgets.QPushButton,'sharedFormLocalCrease')
            carriers=dialog.findChild(QtWidgets.QComboBox,'sharedFormLocalCreaseCarrier')
            target='shared-form-box-local-crease-carrier'
            rows.setCurrentIndex(4);points.setCurrentIndex(2)
            self.assertFalse(add.isEnabled())
            self.assertIn('внутри',add.toolTip())
            self.assertNotIn(target,self.plotter.actors)
            points.setCurrentIndex(4)
            self.assertTrue(add.isEnabled(),add.toolTip())
            self.assertEqual(carriers.count(),1)
            self.assertEqual(carriers.currentData(),(1,4))
            actor=self.plotter.actors[target]
            self.assertFalse(actor.GetPickable())
            mesh=actor.GetMapper().GetInput()
            self.assertEqual(mesh.GetNumberOfLines(),2)
            self.assertAlmostEqual(mesh.GetBounds()[2],22./6.,places=6)
            self.assertAlmostEqual(mesh.GetBounds()[3],22.*5./6.,places=6)
            dialog.findChild(QtWidgets.QDoubleSpinBox,'sharedFormCreaseStrength').setValue(-14.)
            add.click()
            choice=dialog.findChild(QtWidgets.QComboBox,'sharedFormCreaseChoice')
            self.assertEqual(choice.currentData(),(0,.5))
            self.assertEqual(choice.itemData(2),(1,.5))
            self.assertIs(self.manager.parametric_graph,baseline)
            dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=drive):
            self.assertTrue(open_shared_form_box(self.owner,edit_id=feature.id))
        published=self.manager.parametric_graph
        self.assertEqual(shared_local_crease_records(published.feature_step(feature.id).parameters),
                         shared_local_crease_records(expected))

        def remove(_,dialog):
            choice=dialog.findChild(QtWidgets.QComboBox,'sharedFormCreaseChoice')
            remove=dialog.findChild(QtWidgets.QPushButton,'sharedFormUncrease')
            self.assertFalse(remove.isEnabled())
            self.assertIn('Y',choice.itemText(2))
            choice.setCurrentIndex(2)
            self.assertTrue(remove.isEnabled())
            remove.click()
            self.assertEqual(choice.currentData(),(0,.5))
            dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=remove):
            self.assertTrue(open_shared_form_box(self.owner,edit_id=feature.id))
        self.assertEqual(shared_local_crease_records(self.manager.parametric_graph.feature_step(feature.id).parameters),
                         shared_local_crease_records(expected)[:1])
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),published.to_data())
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),baseline.to_data())
