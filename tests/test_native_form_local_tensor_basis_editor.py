"""Russian hosted independent local basis editor: authored nodes, exact display and undo."""
from unittest import TestCase
from unittest.mock import patch

import numpy as np
from PySide6 import QtCore,QtTest,QtWidgets
from UI.model.form_plane import form_chart
from UI.model.form_plane_local_tensor_basis import FORM_PLANE_LOCAL_TENSOR_BASIS
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.form_body_preflight import inspect_form_body
from test_form_plane_local_tensor_basis import base,initial,move_local_tensor_child
import test_native_form_row_mesh_editor as hosted


class NativeLocalTensorBasisEditorTest(TestCase):
    setUp=hosted.NativeFormRowMeshEditorTest.setUp
    setup_graph=hosted.NativeFormRowMeshEditorTest.setup_graph

    def actor(self,key):
        prefix=f'form-local-tensor-{key}-'
        matches=[actor for name,actor in self.plotter.actors.items() if name.startswith(prefix)]
        self.assertEqual(len(matches),1,prefix);return matches[0]

    def choice(self,combo,key):
        index=next(i for i in range(combo.count()) if combo.itemData(i) is not None and tuple(combo.itemData(i))==tuple(key))
        combo.setCurrentIndex(index)

    def invoke(self,step,callback,*,regular,accepted):
        errors=[]
        def drive():
            dialog=self.owner.panel_inputs.active_dialog
            if dialog is None:QtCore.QTimer.singleShot(30,drive);return
            try:
                self.assertEqual(dialog.objectName(),'formLocalTensorBasisTool')
                self.assertEqual(dialog.windowTitle(),'Независимый локальный базис формы…')
                callback(dialog,self.owner.operation_panel.hosted_buttons[2])
            except BaseException as error:errors.append(error);dialog.reject()
        if regular:
            def pick(*_,**__):
                QtCore.QTimer.singleShot(0,drive);return f'2. {step.name}',True
            with patch.object(self.owner.panel_inputs,'getItem',side_effect=pick):
                actual=self.owner.choose_form_plane_local_tensor_basis()
        else:
            QtCore.QTimer.singleShot(0,drive);actual=self.owner.open_form_plane(edit_id=step.id)
        if errors:raise errors[0]
        self.assertEqual(actual,accepted)
        self.assertIsNone(self.owner.panel_inputs.active_dialog)
        self.assertFalse(any(name.startswith('form-local-tensor-') for name in self.plotter.actors))

    def test_insert_independent_children_display_list_movement_fold_keep_cancel_apply_undo(self):
        graph,support,step=self.setup_graph(base());before=graph.to_data();basis=graph.results[support.id]
        for commit in (False,True):
            def scenario(dialog,buttons):
                parent=dialog.findChild(QtWidgets.QComboBox,'localTensorParent')
                control=dialog.findChild(QtWidgets.QComboBox,'localTensorControl')
                display=dialog.findChild(QtWidgets.QComboBox,'localTensorDisplay')
                insert=dialog.findChild(QtWidgets.QPushButton,'insertLocalTensorBasis')
                move=dialog.findChild(QtWidgets.QPushButton,'moveLocalTensorControl')
                vectors=[dialog.findChild(QtWidgets.QDoubleSpinBox,f'localTensor{axis}Delta') for axis in 'XYZ']
                accept=buttons.button(QtWidgets.QDialogButtonBox.Ok)
                self.assertFalse(accept.isEnabled());self.assertEqual(self.actor('base').GetMapper().GetInput().GetNumberOfPoints(),36)
                self.choice(parent,(1,1))
                dialog.findChild(QtWidgets.QDoubleSpinBox,'localTensorUKnot').setValue(23.)
                dialog.findChild(QtWidgets.QDoubleSpinBox,'localTensorVKnot').setValue(52.)
                insert.click()
                label=dialog.findChild(QtWidgets.QLabel,'localTensorStatus')
                self.assertTrue(accept.isEnabled(),label.text());self.assertEqual(control.count(),39)
                self.assertIn('независимых контрольных точек — 39',label.text())
                self.assertIn('производных полюсов — 49',label.text())
                self.assertEqual(self.actor('base').GetMapper().GetInput().GetNumberOfPoints(),35)
                points=self.actor('children').GetMapper().GetInput()
                self.assertEqual(points.GetNumberOfPoints(),4)
                point=tuple(basis.from_local_coords(form_chart(base()).control_rows[1][1]))
                self.assertTrue(all(np.allclose(points.GetPoint(i),point,rtol=0.,atol=2.e-6) for i in range(4)))
                self.assertTrue(all(not self.actor(key).GetPickable() for key in ('base','children','surface','selected')))
                self.assertTrue(insert.isEnabled());self.assertTrue(parent.isEnabled())
                self.assertNotIn((1,1),[tuple(parent.itemData(i)) for i in range(parent.count())])
                QtTest.QTest.keyClick(display,QtCore.Qt.Key_1,QtCore.Qt.AltModifier)
                self.assertFalse(self.actor('surface').GetVisibility());self.assertTrue(self.actor('children').GetVisibility())
                QtTest.QTest.keyClick(display,QtCore.Qt.Key_2,QtCore.Qt.AltModifier)
                self.assertTrue(self.actor('surface').GetVisibility());self.assertTrue(self.actor('children').GetVisibility())
                self.choice(control,('child',0));vectors[2].setValue(.31);move.click()
                self.assertTrue(accept.isEnabled(),label.text())
                marker=self.actor('selected').GetMapper().GetInput().GetPoint(0)
                expected=np.asarray(point)+np.asarray(tuple(basis.z_dir))*.31
                self.assertTrue(np.allclose(marker,expected,rtol=0.,atol=2.e-6))
                self.choice(control,('child',1));vectors[2].setValue(-.27);move.click()
                self.assertTrue(accept.isEnabled(),label.text())
                self.choice(control,('base',4,4));vectors[2].setValue(.48);move.click()
                self.assertTrue(accept.isEnabled(),label.text())
                self.choice(control,('child',1));vectors[0].setValue(200.);move.click()
                self.assertFalse(accept.isEnabled());keep=dialog.findChild(QtWidgets.QPushButton,'keepLocalTensorShape')
                self.assertTrue(keep.isVisible());keep.click();self.assertTrue(accept.isEnabled())
                QtTest.QTest.keyClick(display,QtCore.Qt.Key_3,QtCore.Qt.AltModifier)
                self.assertTrue(self.actor('surface').GetVisibility());self.assertFalse(self.actor('children').GetVisibility())
                self.assertEqual(self.manager.parametric_graph.to_data(),before)
                if commit:accept.click()
                else:buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
            self.invoke(step,scenario,regular=True,accepted=commit)
            if not commit:
                self.assertEqual(self.manager.parametric_graph.to_data(),before)
                self.assertTrue(self.owner.surface_body_scene.actors[step.id].GetVisibility());self.assertFalse(self.manager.graph_undo)
        applied=self.manager.parametric_graph;params=applied.feature_step(step.id).parameters
        self.assertEqual(params[FORM_PLANE_LOCAL_TENSOR_BASIS]['offsets_xyz'],[[0.,0.,.31],[0.,0.,-.27],[0.,0.,0.],[0.,0.,0.]])
        self.assertAlmostEqual(params['heights'][4*6+4]-base()['heights'][4*6+4],.48)
        self.assertTrue(inspect_form_body(applied,step.id).passed);self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),before)

    def test_reopen_original_basis_and_finish_exact_linked_surface_single_undo(self):
        recipe=move_local_tensor_child(initial(),2,(.02,.04,.33));graph,support,step=self.setup_graph(recipe);before=graph.to_data()
        def scenario(dialog,buttons):
            self.assertEqual(dialog.findChild(QtWidgets.QComboBox,'localTensorControl').count(),39)
            self.assertEqual(self.actor('children').GetMapper().GetInput().GetNumberOfPoints(),4)
            self.assertTrue(dialog.findChild(QtWidgets.QPushButton,'insertLocalTensorBasis').isEnabled())
            finish=next(button for button in buttons.buttons() if button.text()==self.owner.shell_language.text('Finish Form'))
            self.assertTrue(finish.isEnabled());finish.click()
        self.invoke(step,scenario,regular=False,accepted=True)
        applied=self.manager.parametric_graph;output,=[item for item in applied.features if item.kind==FORM_PLANE_OUTPUT_KIND]
        self.assertEqual(output.input_id,step.id);self.assertTrue(inspect_form_body(applied,output.id).passed)
        self.assertEqual(applied.feature_step(step.id).parameters,recipe)
        self.assertEqual(len(self.manager.graph_undo),1);self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),before)
