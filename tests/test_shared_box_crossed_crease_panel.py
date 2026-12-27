"""The Form Box editor creates and removes crossing creases as separate edits."""
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtWidgets

from UI.main.form_shared_box_dialog import open_shared_form_box
from UI.model.form_shared_box import SHARED_CROSSED_CREASES, shared_crease_records
from test_shared_box_crossed_creases import design
import test_shared_box_parallel_crease_panel as fixture


class SharedBoxCrossedCreasePanelTest(TestCase):
    setUp=fixture.SharedBoxParallelCreasePanelTest.setUp
    install=fixture.SharedBoxParallelCreasePanelTest.install

    def test_x_and_y_loops_are_distinct_review_and_history_operations(self):
        _,x,y,both=design()
        original,before=self.install(y)
        first,second=shared_crease_records(both)

        def add(_,dialog):
            mode=dialog.findChild(QtWidgets.QComboBox,'sharedFormSelection')
            mode.setCurrentIndex(mode.findData('v_loop'))
            dialog.findChild(QtWidgets.QComboBox,'sharedFormRow').setCurrentIndex(1)
            dialog.findChild(QtWidgets.QComboBox,'sharedFormPoint').setCurrentIndex(2)
            dialog.findChild(QtWidgets.QDoubleSpinBox,'sharedFormCreaseStrength').setValue(-11.)
            action=dialog.findChild(QtWidgets.QPushButton,'sharedFormCrease')
            self.assertTrue(action.isEnabled(),action.toolTip())
            action.click()
            chooser=dialog.findChild(QtWidgets.QComboBox,'sharedFormCreaseChoice')
            self.assertEqual(chooser.count(),3)
            self.assertEqual(chooser.currentData(),(first['axis'],first['at']))
            self.assertIn('X',chooser.currentText())
            self.assertIn('Y',chooser.itemText(2))
            mesh=self.plotter.actors['shared-form-box-crease-removal-target'].GetMapper().GetInput()
            self.assertEqual(mesh.GetNumberOfLines(),4)
            self.assertIs(self.manager.parametric_graph,before)
            dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=add):
            self.assertTrue(open_shared_form_box(self.owner,edit_id=original.id))
        crossed=self.manager.parametric_graph
        self.assertEqual(crossed.feature_step(original.id).parameters[SHARED_CROSSED_CREASES],list((first,second)))
        self.assertEqual(len(self.manager.graph_undo),1)

        def remove(_,dialog):
            chooser=dialog.findChild(QtWidgets.QComboBox,'sharedFormCreaseChoice')
            self.assertIsNone(chooser.currentData())
            self.assertEqual(chooser.itemData(2),(second['axis'],second['at']))
            chooser.setCurrentIndex(2)
            button=dialog.findChild(QtWidgets.QPushButton,'sharedFormUncrease')
            self.assertTrue(button.isEnabled())
            button.click()
            self.assertTrue(chooser.isHidden())
            self.assertEqual(chooser.currentData(),(first['axis'],first['at']))
            self.assertIs(self.manager.parametric_graph,crossed)
            dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=remove):
            self.assertTrue(open_shared_form_box(self.owner,edit_id=original.id))
        final=self.manager.parametric_graph
        self.assertEqual(shared_crease_records(final.feature_step(original.id).parameters),shared_crease_records(x))
        self.assertEqual(len(self.manager.graph_undo),2)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),crossed.to_data())
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),before.to_data())
