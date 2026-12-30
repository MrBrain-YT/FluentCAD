"""Russian hosted original T-mesh creation, authored anchors and atomic Finish."""
from unittest import TestCase
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import numpy as np
from PySide6 import QtCore,QtTest,QtWidgets
from UI.model.form_plane import form_chart
from UI.model.form_plane_t_mesh import FORM_PLANE_T_MESH
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from UI.model.form_body_preflight import inspect_form_body
from UI.model.snapshot import save_snapshot,load_snapshot
import test_form_plane_t_mesh as fixture
import test_native_form_local_tensor_basis_editor as hosted


class NativeTMeshEditorTest(TestCase):
    setUp=hosted.NativeLocalTensorBasisEditorTest.setUp
    setup_graph=hosted.NativeLocalTensorBasisEditorTest.setup_graph
    actor=hosted.NativeLocalTensorBasisEditorTest.actor
    choice=hosted.NativeLocalTensorBasisEditorTest.choice

    def invoke(self,step,callback,*,regular,accepted):
        errors=[]
        def drive():
            dialog=self.owner.panel_inputs.active_dialog
            if dialog is None:QtCore.QTimer.singleShot(30,drive);return
            try:
                self.assertEqual(dialog.objectName(),'formTMeshTool')
                self.assertEqual(dialog.windowTitle(),'Редактировать T-сплайновую сетку…')
                callback(dialog,self.owner.operation_panel.hosted_buttons[2])
            except BaseException as error:errors.append(error);dialog.reject()
        if regular:
            def pick(*_,**__):
                QtCore.QTimer.singleShot(0,drive);return f'2. {step.name}',True
            with patch.object(self.owner.panel_inputs,'getItem',side_effect=pick):
                actual=self.owner.choose_form_plane_t_mesh()
        else:
            QtCore.QTimer.singleShot(0,drive);actual=self.owner.open_form_plane(edit_id=step.id)
        if errors:raise errors[0]
        self.assertEqual(actual,accepted)
        self.assertIsNone(self.owner.panel_inputs.active_dialog)
        self.assertFalse(any(name.startswith('form-local-tensor-') for name in self.plotter.actors))

    def test_create_two_direction_mesh_move_original_anchor_cancel_finish_and_undo(self):
        graph,support,step=self.setup_graph(fixture.base(edited=True))
        before=graph.to_data();frame=graph.results[support.id]
        for commit in (False,True):
            def scenario(dialog,buttons):
                axis=dialog.findChild(QtWidgets.QComboBox,'tMeshAxis');station=dialog.findChild(QtWidgets.QDoubleSpinBox,'tMeshStation')
                lo=dialog.findChild(QtWidgets.QComboBox,'tMeshFrom');hi=dialog.findChild(QtWidgets.QComboBox,'tMeshTo')
                insert=dialog.findChild(QtWidgets.QPushButton,'insertTMeshLine')
                control=dialog.findChild(QtWidgets.QComboBox,'tMeshAnchor');move=dialog.findChild(QtWidgets.QPushButton,'moveTMeshAnchor')
                z=dialog.findChild(QtWidgets.QDoubleSpinBox,'tMeshZDelta');display=dialog.findChild(QtWidgets.QComboBox,'tMeshDisplay')
                status=dialog.findChild(QtWidgets.QLabel,'tMeshStatus')
                accept=buttons.button(QtWidgets.QDialogButtonBox.Ok)
                self.assertFalse(accept.isEnabled())
                def choose_value(combo,value):
                    index=next(i for i in range(combo.count()) if abs(combo.itemData(i)-value)<1.e-10)
                    combo.setCurrentIndex(index)
                station.setValue(25.)
                choose_value(lo,1/6);choose_value(hi,2/6);insert.click()
                self.assertTrue(accept.isEnabled(),status.text());self.assertEqual(control.count(),83)
                axis.setCurrentIndex(axis.findData('v'));station.setValue(75.)
                choose_value(lo,4/6);choose_value(hi,5/6);insert.click()
                self.assertTrue(accept.isEnabled(),status.text());self.assertEqual(control.count(),85)
                self.assertIn('узлов: 85',status.text());self.assertIn('Т-соединений: 4',status.text());self.assertIn('полюсов ядра: 100',status.text())
                self.assertEqual(self.actor('base').GetMapper().GetInput().GetNumberOfPoints(),85)
                self.assertEqual(self.actor('junctions').GetMapper().GetInput().GetNumberOfPoints(),4)
                self.assertEqual(self.actor('cage').GetMapper().GetInput().GetNumberOfLines(),150)
                self.choice(control,(4,5))
                marker=np.asarray(self.actor('selected').GetMapper().GetInput().GetPoint(0))
                QtTest.QTest.keyClick(display,QtCore.Qt.Key_1,QtCore.Qt.AltModifier)
                self.assertFalse(self.actor('surface').GetVisibility());self.assertTrue(self.actor('junctions').GetVisibility())
                QtTest.QTest.keyClick(display,QtCore.Qt.Key_2,QtCore.Qt.AltModifier)
                self.assertTrue(self.actor('cage').GetVisibility());self.assertTrue(self.actor('surface').GetVisibility())
                z.setValue(.45);move.click();self.assertTrue(accept.isEnabled(),status.text())
                moved=np.asarray(self.actor('selected').GetMapper().GetInput().GetPoint(0))
                np.testing.assert_allclose(moved,marker+np.asarray(tuple(frame.z_dir))*.45,rtol=0.,atol=2.e-6)
                self.assertFalse(insert.isEnabled())
                QtTest.QTest.keyClick(display,QtCore.Qt.Key_3,QtCore.Qt.AltModifier)
                self.assertTrue(self.actor('surface').GetVisibility());self.assertFalse(self.actor('junctions').GetVisibility())
                self.assertEqual(self.manager.parametric_graph.to_data(),before)
                if commit:
                    finish=next(button for button in buttons.buttons() if button.text()==self.owner.shell_language.text('Finish Form'))
                    self.assertTrue(finish.isEnabled());finish.click()
                else:buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
            self.invoke(step,scenario,regular=True,accepted=commit)
            if not commit:
                self.assertEqual(self.manager.parametric_graph.to_data(),before);self.assertFalse(self.manager.graph_undo)
                self.assertTrue(self.owner.surface_body_scene.actors[step.id].GetVisibility())
        applied=self.manager.parametric_graph;params=applied.feature_step(step.id).parameters
        self.assertEqual(len(params[FORM_PLANE_T_MESH]['segments']),2)
        self.assertEqual(params[FORM_PLANE_T_MESH]['offsets_xyz'],[{'anchor':[4,5],'delta':[0.,0.,.45]}])
        output,=[f for f in applied.features if f.kind==FORM_PLANE_OUTPUT_KIND]
        self.assertTrue(inspect_form_body(applied,output.id).passed)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),before)
        self.assertTrue(self.manager.redo_solid())
        with TemporaryDirectory() as work:
            path=Path(work)/'T-сетка.fcad';save_snapshot(path,applied.latest_solid,[],[],feature_graph=applied)
            reopened=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(),applied.to_data())
        self.assertEqual(form_chart(reopened.feature_step(step.id).parameters).t_mesh.authored_count,85)
