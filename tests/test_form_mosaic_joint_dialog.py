"""Hosted Form joint tool: exact source-linked preview and a single undo."""
from unittest import TestCase
from PySide6 import QtCore,QtWidgets
from UI.main.form_mosaic_joint_dialog import MARK,PREVIEW
from UI.model.form_body_preflight import inspect_form_body
from test_form_mosaic_joint_edit import state,eval_face
import test_form_bridge_finish_surface as hosted


class FormMosaicJointHostedTest(TestCase):
    setUpClass=classmethod(hosted.FormBridgeFinishSurfaceTest.setUpClass.__func__)
    setUp=hosted.FormBridgeFinishSurfaceTest.setUp

    def install(self,graph):
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.scene.sync(graph)

    def dialog(self,step,driver):
        errors=[]
        def drive():
            pane=self.owner.panel_inputs.active_dialog
            try:
                self.assertEqual(pane.objectName(),'formMosaicJointTool')
                self.assertEqual(pane.windowTitle(),'Изменить общий узел формы…')
                source=pane.findChild(QtWidgets.QComboBox,'formMosaicJointSource')
                self.assertEqual(source.currentData(),step.id)
                joint=pane.findChild(QtWidgets.QComboBox,'formMosaicJointChoice')
                height=pane.findChild(QtWidgets.QDoubleSpinBox,'formMosaicJointHeight')
                review=pane.findChild(QtWidgets.QPushButton,'reviewMosaicJoint')
                buttons=self.owner.operation_panel.hosted_buttons[2]
                accept=buttons.button(QtWidgets.QDialogButtonBox.Ok);cancel=buttons.button(QtWidgets.QDialogButtonBox.Cancel)
                self.assertFalse(accept.isEnabled());self.assertFalse(review.isEnabled())
                driver(pane,joint,height,review,accept,cancel)
            except BaseException as error:
                errors.append(error)
                if pane is not None:pane.reject()
        QtCore.QTimer.singleShot(0,drive)
        result=self.owner.open_form_mosaic_joint(mosaic_id=step.id)
        if errors:raise errors[0]
        self.assertNotIn(MARK,self.plotter.actors);self.assertNotIn(PREVIEW,self.plotter.actors)
        return result

    def test_select_four_owner_junction_preview_recheck_then_apply_atomic_undo(self):
        graph,features,step,support=state();self.install(graph);before=graph.to_data()
        def apply(pane,joint,height,review,accept,cancel):
            index=next(i for i in range(1,joint.count()) if all(f.name in joint.itemText(i) for f in features))
            joint.setCurrentIndex(index)
            self.assertIn(MARK,self.plotter.actors);self.assertFalse(self.plotter.actors[MARK].GetPickable())
            height.setValue(.8);review.click()
            self.assertTrue(accept.isEnabled(),pane.findChild(QtWidgets.QLabel,'formMosaicJointStatus').text())
            self.assertIn('каркасов будет изменено вместе: 4',pane.findChild(QtWidgets.QLabel,'formMosaicJointStatus').text())
            self.assertFalse(self.scene.actors[step.id].GetVisibility());self.assertFalse(self.plotter.actors[PREVIEW].GetPickable())
            self.assertEqual(self.manager.parametric_graph.to_data(),before)
            height.setValue(1.25);self.assertFalse(accept.isEnabled());self.assertTrue(self.scene.actors[step.id].GetVisibility())
            review.click();self.assertTrue(accept.isEnabled());accept.click()
        self.assertTrue(self.dialog(step,apply));candidate=self.manager.parametric_graph
        self.assertEqual(len(candidate.features),len(graph.features));self.assertTrue(inspect_form_body(candidate,step.id).passed)
        shift=eval_face(candidate,features[0].id,1.,1.)-eval_face(graph,features[0].id,1.,1.)
        self.assertLess((shift-graph.results[support.id].z_dir*1.25).length,2.e-8)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),before)

    def test_seam_preview_and_cancel_preserves_original_cages_and_shell_visibility(self):
        graph,features,step,_=state(tilted=False);self.install(graph);before=graph.to_data()
        def cancel_review(pane,joint,height,review,accept,cancel):
            joint.setCurrentIndex(1);height.setValue(.6);review.click()
            self.assertTrue(accept.isEnabled(),pane.findChild(QtWidgets.QLabel,'formMosaicJointStatus').text())
            self.assertTrue(self.plotter.actors[MARK].GetMapper().GetInput().GetNumberOfLines()>0)
            self.assertIn('каркасов будет изменено вместе: 2',pane.findChild(QtWidgets.QLabel,'formMosaicJointStatus').text())
            cancel.click()
        self.assertFalse(self.dialog(step,cancel_review));self.assertEqual(self.manager.parametric_graph.to_data(),before)
        self.assertTrue(self.scene.actors[step.id].GetVisibility());self.assertFalse(self.manager.graph_undo)

    def test_hidden_mosaic_disables_canvas_picker_but_list_remains_available(self):
        graph,features,step,_=state(tilted=False);self.install(graph)
        self.assertTrue(self.scene.set_visible(step.id,False));before=graph.to_data()
        def cancel_review(pane,joint,height,review,accept,cancel):
            pick=pane.findChild(QtWidgets.QPushButton,'pickMosaicJoint')
            self.assertFalse(pick.isEnabled());self.assertIsNone(self.manager.operation_scene_click)
            self.assertGreater(joint.count(),1);joint.setCurrentIndex(1);height.setValue(.3)
            self.assertTrue(review.isEnabled());self.assertNotIn(MARK,self.plotter.actors)
            cancel.click()
        self.assertFalse(self.dialog(step,cancel_review));self.assertEqual(self.manager.parametric_graph.to_data(),before)
        self.assertFalse(self.scene.actors[step.id].GetVisibility());self.assertFalse(self.manager.graph_undo)
