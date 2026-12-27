"""The editor selects and removes each of two bounded crease strips separately."""
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtWidgets

from UI.main.form_shared_box_dialog import open_shared_form_box
from UI.model.form_shared_box import SHARED_LOCAL_CREASE, SHARED_PAIRED_LOCAL_CREASES, shared_local_crease_records
from test_shared_box_paired_local_creases import design
import test_shared_box_parallel_crease_panel as helpers


class SharedBoxPairedLocalCreasePanelTest(TestCase):
    setUp=helpers.SharedBoxParallelCreasePanelTest.setUp
    install=helpers.SharedBoxParallelCreasePanelTest.install

    def test_add_second_carrier_then_remove_only_first_using_the_named_station(self):
        _,initial,paired,row=design()
        first,second=shared_local_crease_records(paired)
        feature,baseline=self.install(initial)

        def drive(_,dialog):
            loop=dialog.findChild(QtWidgets.QComboBox,'sharedFormSelection')
            loop.setCurrentIndex(loop.findData('u_loop'))
            dialog.findChild(QtWidgets.QComboBox,'sharedFormRow').setCurrentIndex(row)
            dialog.findChild(QtWidgets.QComboBox,'sharedFormPoint').setCurrentIndex(1)
            add=dialog.findChild(QtWidgets.QPushButton,'sharedFormLocalCrease')
            carriers=dialog.findChild(QtWidgets.QComboBox,'sharedFormLocalCreaseCarrier')
            self.assertTrue(add.isEnabled(),add.toolTip())
            carriers.setCurrentIndex(next(i for i in range(carriers.count()) if carriers.itemData(i)==(0,5)))
            dialog.findChild(QtWidgets.QDoubleSpinBox,'sharedFormCreaseStrength').setValue(-15.)
            add.click()
            choose=dialog.findChild(QtWidgets.QComboBox,'sharedFormCreaseChoice')
            self.assertEqual(choose.count(),3)
            self.assertEqual(choose.currentData(),(second['hinge']['axis'],second['hinge']['at']))
            self.assertFalse(add.isEnabled())
            self.assertIs(self.manager.parametric_graph,baseline)
            target='shared-form-box-crease-removal-target'
            other_mesh=self.plotter.actors[target].GetMapper().GetInput()
            before=other_mesh.GetPoint(0)
            choose.setCurrentIndex(1)
            self.assertEqual(choose.currentData(),(first['hinge']['axis'],first['hinge']['at']))
            actor=self.plotter.actors[target]
            self.assertFalse(actor.GetPickable())
            selected=actor.GetMapper().GetInput()
            self.assertEqual(selected.GetNumberOfLines(),2)
            self.assertGreater(abs(selected.GetPoint(0)[1]-before[1]),5.)
            remove=dialog.findChild(QtWidgets.QPushButton,'sharedFormUncrease')
            self.assertTrue(remove.isEnabled())
            self.assertIn('локальную складку',remove.text())
            remove.click()
            self.assertEqual(choose.count(),2)
            self.assertTrue(choose.isHidden())
            self.assertEqual(choose.currentData(),(second['hinge']['axis'],second['hinge']['at']))
            self.assertIs(self.manager.parametric_graph,baseline)
            dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=drive):
            self.assertTrue(open_shared_form_box(self.owner,edit_id=feature.id))
        stored=self.manager.parametric_graph.feature_step(feature.id).parameters
        self.assertEqual(stored[SHARED_LOCAL_CREASE],second)
        self.assertNotIn(SHARED_PAIRED_LOCAL_CREASES,stored)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),baseline.to_data())

    def test_reopened_pair_requires_explicit_selection_before_preview_or_removal(self):
        _,_,paired,_=design()
        feature,graph=self.install(paired)

        def cancel(_,dialog):
            choose=dialog.findChild(QtWidgets.QComboBox,'sharedFormCreaseChoice')
            action=dialog.findChild(QtWidgets.QPushButton,'sharedFormUncrease')
            self.assertIsNone(choose.currentData())
            self.assertFalse(action.isEnabled())
            self.assertNotIn('shared-form-box-crease-removal-target',self.plotter.actors)
            choose.setCurrentIndex(2)
            self.assertTrue(action.isEnabled())
            self.assertIn('shared-form-box-crease-removal-target',self.plotter.actors)
            dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Cancel).click()
            return dialog.result()

        with patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=cancel):
            self.assertFalse(open_shared_form_box(self.owner,edit_id=feature.id))
        self.assertIs(self.manager.parametric_graph,graph)
        self.assertNotIn('shared-form-box-crease-removal-target',self.plotter.actors)

    def test_retune_explicit_second_crease_keeps_first_and_reverts_with_one_undo(self):
        _,_,paired,_=design()
        first,second=shared_local_crease_records(paired)
        feature,baseline=self.install(paired)

        def drive(_,dialog):
            choose=dialog.findChild(QtWidgets.QComboBox,'sharedFormCreaseChoice')
            retune=dialog.findChild(QtWidgets.QPushButton,'sharedFormRetuneLocalCrease')
            strength=dialog.findChild(QtWidgets.QDoubleSpinBox,'sharedFormRecordedCreaseStrength')
            new_strength=dialog.findChild(QtWidgets.QDoubleSpinBox,'sharedFormCreaseStrength')
            self.assertFalse(retune.isEnabled())
            self.assertFalse(strength.isEnabled())
            choose.setCurrentIndex(1)
            self.assertEqual(strength.value(),100.*first['hinge']['strength'])
            choose.setCurrentIndex(2)
            self.assertTrue(retune.isEnabled())
            self.assertEqual(strength.value(),-15.)
            self.assertEqual(new_strength.value(),12.)
            self.assertIn('силу',retune.text())
            strength.setValue(8.5)
            retune.click()
            self.assertEqual(choose.currentData(),(second['hinge']['axis'],second['hinge']['at']))
            self.assertEqual(strength.value(),8.5)
            self.assertIs(self.manager.parametric_graph,baseline)
            choose.setCurrentIndex(1)
            self.assertEqual(strength.value(),100.*first['hinge']['strength'])
            choose.setCurrentIndex(2)
            self.assertEqual(strength.value(),8.5)
            dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=drive):
            self.assertTrue(open_shared_form_box(self.owner,edit_id=feature.id))
        stored=self.manager.parametric_graph.feature_step(feature.id).parameters
        self.assertEqual(shared_local_crease_records(stored),(
            first,{**second,'hinge':{**second['hinge'],'strength':.085}}))
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),baseline.to_data())

    def test_cancel_retune_keeps_persisted_local_field_and_original_cage(self):
        _,initial,_,_=design()
        feature,baseline=self.install(initial)

        def cancel(_,dialog):
            retune=dialog.findChild(QtWidgets.QPushButton,'sharedFormRetuneLocalCrease')
            self.assertTrue(retune.isEnabled())
            strength=dialog.findChild(QtWidgets.QDoubleSpinBox,'sharedFormRecordedCreaseStrength')
            self.assertEqual(strength.value(),100.*shared_local_crease_records(initial)[0]['hinge']['strength'])
            strength.setValue(-10.)
            retune.click()
            self.assertEqual(strength.value(),-10.)
            dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Cancel).click()
            return dialog.result()

        with patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=cancel):
            self.assertFalse(open_shared_form_box(self.owner,edit_id=feature.id))
        self.assertIs(self.manager.parametric_graph,baseline)
        self.assertEqual(self.manager.parametric_graph.feature_step(feature.id).parameters,initial)
