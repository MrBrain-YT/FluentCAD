"""A bounded native crease has an explicit support strip and its own two-face preview."""
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtWidgets

from UI.main.form_shared_box_dialog import open_shared_form_box
from UI.model.form_shared_box import SHARED_LOCAL_CREASE,shared_box_chart
from UI.model.shared_box_local_crease import native_shared_local_crease_edges
from test_shared_box_local_crease import design
import test_shared_box_parallel_crease_panel as fixture


class SharedBoxLocalCreasePanelTest(TestCase):
    setUp=fixture.SharedBoxParallelCreasePanelTest.setUp
    install=fixture.SharedBoxParallelCreasePanelTest.install

    def test_select_carrier_create_and_reopen_removal_preview_without_touching_other_geometry(self):
        base,bounded=design()
        original,before=self.install(base)
        expected=bounded[SHARED_LOCAL_CREASE]
        actor_name='shared-form-box-crease-removal-target'

        def add(_,dialog):
            toggle=dialog.findChild(QtWidgets.QPushButton,'sharedFormLocalCrease')
            combo=dialog.findChild(QtWidgets.QComboBox,'sharedFormLocalCreaseCarrier')
            mode=dialog.findChild(QtWidgets.QComboBox,'sharedFormSelection')
            self.assertFalse(toggle.isEnabled())
            mode.setCurrentIndex(mode.findData('u_loop'))
            dialog.findChild(QtWidgets.QComboBox,'sharedFormRow').setCurrentIndex(2)
            dialog.findChild(QtWidgets.QComboBox,'sharedFormPoint').setCurrentIndex(1)
            self.assertTrue(toggle.isEnabled(),toggle.toolTip())
            self.assertTrue(combo.isEnabled())
            index=next(i for i in range(combo.count()) if combo.itemData(i)==(0,4))
            combo.setCurrentIndex(index)
            self.assertIn('Полоса X',combo.currentText())
            carrier_actor=self.plotter.actors['shared-form-box-local-crease-carrier']
            self.assertFalse(carrier_actor.GetPickable())
            carrier_mesh=carrier_actor.GetMapper().GetInput()
            self.assertEqual(carrier_mesh.GetNumberOfLines(),2)
            limits=carrier_mesh.GetBounds()
            self.assertGreater(limits[0],4.)
            self.assertLess(limits[1],22.)
            self.assertIs(self.manager.parametric_graph,before)
            dialog.findChild(QtWidgets.QDoubleSpinBox,'sharedFormCreaseStrength').setValue(21.)
            toggle.click()
            self.assertNotIn('shared-form-box-local-crease-carrier',self.plotter.actors)
            self.assertTrue(actor_name in self.plotter.actors,[label.text() for label in dialog.findChildren(QtWidgets.QLabel)][-5:])
            actor=self.plotter.actors[actor_name]
            self.assertFalse(actor.GetPickable())
            mesh=actor.GetMapper().GetInput()
            self.assertEqual(mesh.GetNumberOfLines(),2)
            self.assertEqual(mesh.GetNumberOfPoints(),50)
            edges=native_shared_local_crease_edges(shared_box_chart(bounded),expected)
            first=mesh.GetPoint(0)
            for actual,wanted in zip(first,edges[0].position_at(0.),strict=True):
                self.assertAlmostEqual(actual,wanted,places=7)
            self.assertFalse(toggle.isEnabled())
            self.assertIs(self.manager.parametric_graph,before)
            dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()
        with patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=add):
            self.assertTrue(open_shared_form_box(self.owner,edit_id=original.id))
        creased=self.manager.parametric_graph
        self.assertEqual(creased.feature_step(original.id).parameters[SHARED_LOCAL_CREASE],expected)

        def remove(_,dialog):
            button=dialog.findChild(QtWidgets.QPushButton,'sharedFormUncrease')
            self.assertTrue(button.isEnabled(),button.toolTip())
            self.assertIn('локальную складку',button.text())
            self.assertTrue(actor_name in self.plotter.actors,[label.text() for label in dialog.findChildren(QtWidgets.QLabel)][-5:])
            button.click()
            self.assertNotIn(actor_name,self.plotter.actors)
            self.assertIs(self.manager.parametric_graph,creased)
            dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()
        with patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=remove):
            self.assertTrue(open_shared_form_box(self.owner,edit_id=original.id))
        self.assertNotIn(SHARED_LOCAL_CREASE,self.manager.parametric_graph.feature_step(original.id).parameters)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),creased.to_data())
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),before.to_data())
