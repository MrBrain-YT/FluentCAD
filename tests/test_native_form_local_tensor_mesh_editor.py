"""Plural original basis promotion through the actual Russian Form editor."""
from unittest import TestCase
import numpy as np
from PySide6 import QtWidgets
from UI.model.form_plane import form_chart
from UI.model.form_plane_local_tensor_basis import FORM_PLANE_LOCAL_TENSOR_BASIS
from UI.model.form_plane_local_tensor_mesh import FORM_PLANE_LOCAL_TENSOR_MESH
from UI.model.form_body_preflight import inspect_form_body
from UI.model.form_plane_output import FORM_PLANE_OUTPUT_KIND
from test_form_plane_local_tensor_mesh import promoted
from test_form_plane_local_tensor_basis import base
import test_native_form_local_tensor_basis_editor as hosted


class NativeLocalTensorMeshEditorTest(TestCase):
    setUp=hosted.NativeLocalTensorBasisEditorTest.setUp
    setup_graph=hosted.NativeLocalTensorBasisEditorTest.setup_graph
    invoke=hosted.NativeLocalTensorBasisEditorTest.invoke
    actor=hosted.NativeLocalTensorBasisEditorTest.actor
    choice=hosted.NativeLocalTensorBasisEditorTest.choice

    def test_promote_second_original_parent_keeps_first_nonzero_child_and_single_undo(self):
        graph,support,step=self.setup_graph(base());before=graph.to_data();frame=graph.results[support.id]
        for commit in (False,True):
            def scenario(dialog,buttons):
                parent=dialog.findChild(QtWidgets.QComboBox,'localTensorParent')
                control=dialog.findChild(QtWidgets.QComboBox,'localTensorControl')
                insert=dialog.findChild(QtWidgets.QPushButton,'insertLocalTensorBasis')
                move=dialog.findChild(QtWidgets.QPushButton,'moveLocalTensorControl')
                z=dialog.findChild(QtWidgets.QDoubleSpinBox,'localTensorZDelta')
                u_knot=dialog.findChild(QtWidgets.QDoubleSpinBox,'localTensorUKnot')
                v_knot=dialog.findChild(QtWidgets.QDoubleSpinBox,'localTensorVKnot')
                status=dialog.findChild(QtWidgets.QLabel,'localTensorStatus')
                accept=buttons.button(QtWidgets.QDialogButtonBox.Ok)
                self.choice(parent,(1,1));u_knot.setValue(23.);v_knot.setValue(52.);insert.click()
                self.assertTrue(accept.isEnabled(),status.text());self.assertEqual(control.count(),39)
                self.choice(control,('child',2));z.setValue(.33);move.click()
                self.assertTrue(accept.isEnabled(),status.text())
                first_marker=np.asarray(self.actor('selected').GetMapper().GetInput().GetPoint(0))
                expected=np.asarray(tuple(frame.from_local_coords(form_chart(base()).control_rows[1][1])))+np.asarray(tuple(frame.z_dir))*.33
                self.assertTrue(np.allclose(first_marker,expected,rtol=0.,atol=2.e-6))
                self.choice(parent,(4,4));self.assertFalse(move.isEnabled());self.assertIsNone(control.currentData())
                u_knot.setValue(74.);v_knot.setValue(81.);insert.click()
                self.assertTrue(accept.isEnabled(),status.text());self.assertEqual(control.count(),42)
                self.assertIn('независимых контрольных точек — 42',status.text())
                self.assertIn('производных полюсов — 64',status.text())
                self.assertEqual(self.actor('base').GetMapper().GetInput().GetNumberOfPoints(),34)
                self.assertEqual(self.actor('children').GetMapper().GetInput().GetNumberOfPoints(),8)
                keys=[tuple(control.itemData(i)) for i in range(control.count())]
                self.assertIn(('child',1,1,2),keys);self.assertIn(('child',4,4,0),keys)
                self.assertNotIn(('base',1,1),keys);self.assertNotIn(('base',4,4),keys)
                self.choice(control,('child',1,1,2))
                self.assertTrue(np.allclose(self.actor('selected').GetMapper().GetInput().GetPoint(0),first_marker,rtol=0.,atol=2.e-6))
                self.choice(control,('child',4,4,2));z.setValue(-.27);move.click()
                self.assertTrue(accept.isEnabled(),status.text())
                expected=np.asarray(tuple(frame.from_local_coords(form_chart(base()).control_rows[4][4])))-np.asarray(tuple(frame.z_dir))*.27
                self.assertTrue(np.allclose(self.actor('selected').GetMapper().GetInput().GetPoint(0),expected,rtol=0.,atol=2.e-6))
                self.assertEqual(self.manager.parametric_graph.to_data(),before)
                if commit:accept.click()
                else:buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
            self.invoke(step,scenario,regular=True,accepted=commit)
            if not commit:
                self.assertEqual(self.manager.parametric_graph.to_data(),before)
                self.assertTrue(self.owner.surface_body_scene.actors[step.id].GetVisibility());self.assertFalse(self.manager.graph_undo)
        applied=self.manager.parametric_graph;params=applied.feature_step(step.id).parameters
        self.assertNotIn(FORM_PLANE_LOCAL_TENSOR_BASIS,params)
        self.assertEqual([x['parent'] for x in params[FORM_PLANE_LOCAL_TENSOR_MESH]],[[1,1],[4,4]])
        self.assertAlmostEqual(params[FORM_PLANE_LOCAL_TENSOR_MESH][0]['offsets_xyz'][2][2],.33)
        self.assertAlmostEqual(params[FORM_PLANE_LOCAL_TENSOR_MESH][1]['offsets_xyz'][2][2],-.27)
        self.assertEqual(len(self.manager.graph_undo),1);self.assertTrue(inspect_form_body(applied,step.id).passed)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),before)

    def test_reopen_plural_exact_source_and_finish_linked_output(self):
        _,recipe=promoted();graph,support,step=self.setup_graph(recipe);before=graph.to_data()
        def scenario(dialog,buttons):
            self.assertEqual(dialog.findChild(QtWidgets.QComboBox,'localTensorControl').count(),42)
            self.assertEqual(self.actor('children').GetMapper().GetInput().GetNumberOfPoints(),8)
            finish=next(button for button in buttons.buttons() if button.text()==self.owner.shell_language.text('Finish Form'))
            self.assertTrue(finish.isEnabled());finish.click()
        self.invoke(step,scenario,regular=False,accepted=True)
        applied=self.manager.parametric_graph;output,=[item for item in applied.features if item.kind==FORM_PLANE_OUTPUT_KIND]
        self.assertEqual(output.input_id,step.id);self.assertEqual(applied.feature_step(step.id).parameters,recipe)
        self.assertTrue(inspect_form_body(applied,output.id).passed);self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),before)
