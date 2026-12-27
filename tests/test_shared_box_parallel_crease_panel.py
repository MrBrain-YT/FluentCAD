"""The second Form Box crease can be added and independently removed in the editor."""
from unittest import TestCase
from unittest.mock import Mock, patch

import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.form_shared_box_dialog import open_shared_form_box
from UI.main.shell_language import ShellLanguage
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.form_shared_box import SHARED_CREASE_CAGE, SHARED_PARALLEL_CREASES, shared_crease_records
from test_shared_box_parallel_creases import design
from test_sketch_scene_constraints import dispose_viewport_test_widget


class SharedBoxParallelCreasePanelTest(TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.plotter = pv.Plotter(off_screen=True, window_size=(640,460))
        self.addCleanup(self.plotter.close)
        self.owner = LayoutManager.__new__(LayoutManager)
        self.owner.window = QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,self.owner.window)
        self.owner.plotter = self.plotter
        self.owner.report_status = Mock()
        self.owner.shell_language = ShellLanguage(self.owner)
        self.owner.shell_language.locale = 'Russian'
        self.manager = self.owner.action_manager = ActionManager(self.plotter)

    def install(self, params):
        form=Feature.create('Коробка с общими петлями','form_box',params)
        self.manager.install_parametric_graph(FeatureGraph([form]),reset_history=True)
        return form,self.manager.parametric_graph

    def test_add_second_then_remove_first_as_one_undoable_operation(self):
        _,once,twice,selection=design()
        first,second=shared_crease_records(twice)
        feature,before=self.install(once)

        def drive(_,dialog):
            mode=dialog.findChild(QtWidgets.QComboBox,'sharedFormSelection')
            mode.setCurrentIndex(mode.findData('u_loop'))
            row,col=(dialog.findChild(QtWidgets.QComboBox,key) for key in ('sharedFormRow','sharedFormPoint'))
            row.setCurrentIndex(selection[0])
            col.setCurrentIndex(selection[1])
            button=dialog.findChild(QtWidgets.QPushButton,'sharedFormCrease')
            self.assertTrue(button.isEnabled(),button.toolTip())
            power=dialog.findChild(QtWidgets.QDoubleSpinBox,'sharedFormCreaseStrength')
            power.setValue(-9.)
            button.click()
            chooser=dialog.findChild(QtWidgets.QComboBox,'sharedFormCreaseChoice')
            remove=dialog.findChild(QtWidgets.QPushButton,'sharedFormUncrease')
            self.assertEqual(chooser.count(),3)
            self.assertFalse(chooser.isHidden())
            self.assertEqual(chooser.currentData(),(second['axis'],second['at']))
            self.assertIs(self.manager.parametric_graph,before)
            self.assertEqual(chooser.itemData(1),(first['axis'],first['at']))
            chooser.setCurrentIndex(1)
            self.assertTrue(remove.isEnabled())
            remove.click()
            self.assertEqual(chooser.count(),2)
            self.assertTrue(chooser.isHidden())
            self.assertEqual(chooser.currentData(),(second['axis'],second['at']))
            self.assertIs(self.manager.parametric_graph,before)
            dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok).click()
            return dialog.result()

        with patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=drive):
            self.assertTrue(open_shared_form_box(self.owner,edit_id=feature.id),self.owner.report_status.call_args_list)
        stored=self.manager.parametric_graph.feature_step(feature.id)
        self.assertEqual(stored.parameters[SHARED_CREASE_CAGE],second)
        self.assertNotIn(SHARED_PARALLEL_CREASES,stored.parameters)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),before.to_data())

    def test_reopened_pair_waits_for_explicit_choice_and_cancel_does_not_edit_document(self):
        _,_,twice,_=design()
        feature,before=self.install(twice)
        records=shared_crease_records(twice)

        def drive(_,dialog):
            chooser=dialog.findChild(QtWidgets.QComboBox,'sharedFormCreaseChoice')
            remove=dialog.findChild(QtWidgets.QPushButton,'sharedFormUncrease')
            self.assertEqual(chooser.count(),3)
            self.assertIsNone(chooser.currentData())
            self.assertFalse(remove.isEnabled())
            self.assertIn('Выберите',chooser.currentText())
            for index,record in enumerate(records,1):
                self.assertEqual(chooser.itemData(index),(record['axis'],record['at']))
            name='shared-form-box-crease-removal-target'
            self.assertNotIn(name,self.plotter.actors)
            for index in (1,2):
                chooser.setCurrentIndex(index)
                self.assertTrue(remove.isEnabled(),remove.toolTip())
                actor=self.plotter.actors[name]
                self.assertFalse(actor.GetPickable())
                mesh=actor.GetMapper().GetInput()
                self.assertEqual(mesh.GetNumberOfLines(),4)
                self.assertEqual(mesh.GetNumberOfPoints(),100)
                if index==1:
                    prior=mesh.GetPoint(0)
                else:
                    self.assertGreater(abs(mesh.GetPoint(0)[1]-prior[1]),10.)
            remove.click()
            self.assertNotIn(name,self.plotter.actors)
            self.assertIs(self.manager.parametric_graph,before)
            dialog.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Cancel).click()
            return dialog.result()

        with patch('UI.main.form_shared_box_dialog.run_viewport_tool',side_effect=drive):
            self.assertFalse(open_shared_form_box(self.owner,edit_id=feature.id))
        self.assertIs(self.manager.parametric_graph,before)
        self.assertEqual(len(self.manager.graph_undo),0)
        self.app.sendPostedEvents(None,QtCore.QEvent.DeferredDelete)
