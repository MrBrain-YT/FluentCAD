"""Finish a Form Bridge in the hosted UI while retaining the editable source."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock

import pyvista as pv
from PySide6 import QtCore, QtWidgets

from UI.main.content import LayoutManager
from UI.main.shell_language import ShellLanguage
from UI.main.surface_body_scene import SurfaceBodyScene
from UI.model.ActionManager import ActionManager
from UI.model.form_bridge import FORM_BRIDGE_KIND
from UI.model.form_bridge_output import FORM_BRIDGE_OUTPUT_KIND
from UI.model.snapshot import load_snapshot, save_snapshot
from test_form_bridge import native
from test_form_plane import host_viewport_forms
from test_form_warped_bridge import warped_fixture
from test_sketch_scene_constraints import dispose_viewport_test_widget


class FormBridgeFinishSurfaceTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        owner=self.owner=LayoutManager.__new__(LayoutManager)
        owner.window=QtWidgets.QMainWindow()
        self.addCleanup(dispose_viewport_test_widget,owner.window)
        host_viewport_forms(owner)
        owner.plotter=self.plotter=pv.Plotter(off_screen=True,window_size=(670,510))
        self.addCleanup(self.plotter.close)
        owner.report_status=Mock()
        owner.shell_language=ShellLanguage(owner)
        owner.shell_language.locale='Russian'
        owner.action_manager=self.manager=ActionManager(self.plotter)
        owner.surface_body_scene=self.scene=SurfaceBodyScene(self.plotter)
        self.graph,self.start,self.end,self.bridge=warped_fixture('v',curvature=True)
        self.manager.install_parametric_graph(self.graph,allow_empty=True,reset_history=True)
        self.scene.sync(self.graph)
        self.manager.timeline_callback=lambda:self.scene.sync(self.manager.parametric_graph)
        self.plotter.show(auto_close=False)

    def run_review(self,driver,*,edit_id=None):
        errors=[]
        def drive():
            pane=self.owner.panel_inputs.active_dialog
            try:
                self.assertEqual(pane.objectName(),'formBridgeTool')
                buttons=self.owner.operation_panel.hosted_buttons[2]
                check=pane.findChild(QtWidgets.QCheckBox,'formBridgeFinishSurface')
                driver(pane,buttons,check)
            except BaseException as exc:
                errors.append(exc)
                if pane is not None:
                    pane.reject()
        QtCore.QTimer.singleShot(0,drive)
        result=self.owner.open_form_bridge(edit_id=edit_id)
        if errors:
            raise errors[0]
        for name in ('form-bridge-preview','form-bridge-start-boundary','form-bridge-end-boundary'):
            self.assertNotIn(name,self.plotter.actors)
        return result

    def set_valid_settings(self,pane):
        picker=pane.findChild(QtWidgets.QComboBox,'formBridgeDirection')
        picker.setCurrentIndex(picker.findData('v'))
        pane.findChild(QtWidgets.QCheckBox,'formBridgeWarped').setChecked(True)
        pane.findChild(QtWidgets.QCheckBox,'formBridgeCurvature').setChecked(True)

    def test_create_with_finish_checkbox_saves_both_steps_in_one_undo_and_reopens(self):
        def review(pane,buttons,check):
            self.assertFalse(check.isChecked())
            self.set_valid_settings(pane)
            check.setChecked(True)
            commit=buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.assertTrue(commit.isEnabled())
            self.assertEqual(commit.text(),'Завершить мост как поверхность')
            self.assertEqual(len(self.manager.parametric_graph.features),2)
            commit.click()

        self.assertTrue(self.run_review(review))
        graph=self.manager.parametric_graph
        bridge,result=graph.features[-2:]
        self.assertEqual((bridge.kind,result.kind),(FORM_BRIDGE_KIND,FORM_BRIDGE_OUTPUT_KIND))
        self.assertEqual((bridge.input_id,bridge.parameters['end'],result.input_id),
                         (self.start.id,self.end.id,bridge.id))
        visible={identity:shown for identity,_,shown in self.scene.visible_rows()}
        self.assertEqual(visible,{self.start.id:True,self.end.id:True,bridge.id:False,result.id:True})
        with TemporaryDirectory() as directory:
            saved=Path(directory,'Готовый мост.fcad')
            save_snapshot(saved,None,[],[],feature_graph=graph)
            reopened=load_snapshot(saved,include_feature_graph=True)[-1]
            self.assertEqual(reopened.to_data(),graph.to_data())
            self.assertLess(native(reopened,bridge).Value(.37,.54).Distance(
                native(reopened,result).Value(.37,.54)),1.e-9)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),self.graph.to_data())

    def test_existing_bridge_can_be_finished_and_cancel_restores_result_visibility(self):
        graph=self.graph.inserting(len(self.graph.features),[self.bridge])
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        def finish(_pane,buttons,check):
            self.assertTrue(check.isEnabled())
            check.setChecked(True)
            buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        self.assertTrue(self.run_review(finish,edit_id=self.bridge.id))
        finished=self.manager.parametric_graph
        output=finished.features[-1]
        self.assertEqual(output.kind,FORM_BRIDGE_OUTPUT_KIND)
        actor=self.scene.actors[output.id]
        self.assertTrue(actor.GetVisibility())

        def cancel(pane,buttons,check):
            self.assertTrue(check.isChecked())
            self.assertFalse(check.isEnabled())
            self.assertFalse(actor.GetVisibility())
            pane.findChild(QtWidgets.QCheckBox,'formBridgeCurvature').setChecked(False)
            buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
        self.assertFalse(self.run_review(cancel,edit_id=self.bridge.id))
        self.assertIs(self.manager.parametric_graph,finished)
        self.assertTrue(actor.GetVisibility())

        def edit(pane,buttons,check):
            self.assertFalse(check.isEnabled())
            pane.findChild(QtWidgets.QCheckBox,'formBridgeCurvature').setChecked(False)
            buttons.button(QtWidgets.QDialogButtonBox.Ok).click()
        self.assertTrue(self.run_review(edit,edit_id=self.bridge.id))
        updated=self.manager.parametric_graph
        self.assertEqual([step.id for step in updated.features if step.kind==FORM_BRIDGE_OUTPUT_KIND],[output.id])
        self.assertLess(native(updated,self.bridge).Value(.4,.6).Distance(native(updated,output).Value(.4,.6)),1.e-9)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),finished.to_data())
