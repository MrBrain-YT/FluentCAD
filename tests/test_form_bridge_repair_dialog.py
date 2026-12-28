"""Review a valid exact tangent alternative separately from applying it."""
from unittest import TestCase

from PySide6 import QtWidgets

from UI.model.form_bridge import FORM_BRIDGE_KIND
from UI.model.form_warped_bridge import CURVATURE_BRIDGE, WARPED_BRIDGE
from test_form_bridge_repair import repair_fixture
import test_form_bridge_finish_surface as host_fixture


class BridgeRepairDialogTest(TestCase):
    def setUp(self):
        self.host=host_fixture.FormBridgeFinishSurfaceTest()
        self.addCleanup(self.host.doCleanups)
        self.host.setUpClass()
        self.host.setUp()
        self.graph,self.a,self.b,_=repair_fixture()
        self.manager=self.host.manager
        self.manager.install_parametric_graph(self.graph,allow_empty=True,reset_history=True)

    def test_c2_refusal_needs_explicit_preview_and_then_finish(self):
        for apply in (False,True):
            def act(pane,buttons,_):
                self.assertFalse(pane.findChild(QtWidgets.QCheckBox,'formBridgeCurvature').isChecked())
                warped=pane.findChild(QtWidgets.QCheckBox,'formBridgeWarped')
                curve=pane.findChild(QtWidgets.QCheckBox,'formBridgeCurvature')
                repair=pane.findChild(QtWidgets.QPushButton,'formBridgeRepairTangent')
                warped.setChecked(True)
                curve.setChecked(True)
                ok=buttons.button(QtWidgets.QDialogButtonBox.Ok)
                self.assertTrue(curve.isChecked())
                self.assertFalse(ok.isEnabled())
                self.assertFalse(repair.isHidden())
                self.assertIn('Предпросмотр',repair.text())
                self.assertNotIn('form-bridge-preview',self.host.plotter.actors)
                repair.click()
                self.assertFalse(curve.isChecked())
                self.assertTrue(ok.isEnabled())
                self.assertTrue(repair.isHidden())
                self.assertIn('form-bridge-preview',self.host.plotter.actors)
                self.assertIs(self.manager.parametric_graph,self.graph)
                self.assertFalse(self.manager.graph_undo)
                buttons.button(QtWidgets.QDialogButtonBox.Ok if apply else QtWidgets.QDialogButtonBox.Cancel).click()
            self.assertEqual(self.host.run_review(act),apply)
            if not apply:
                self.assertIs(self.manager.parametric_graph,self.graph)
        authored=self.manager.parametric_graph.features[-1]
        self.assertEqual(authored.kind,FORM_BRIDGE_KIND)
        self.assertEqual(authored.input_id,self.a.id)
        self.assertEqual(authored.parameters,{'end':self.b.id,WARPED_BRIDGE:True})
        self.assertNotIn(CURVATURE_BRIDGE,authored.parameters)
        self.assertEqual(len(self.manager.graph_undo),1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),self.graph.to_data())

    def test_repair_existing_blocked_bridge_restores_the_same_linked_result(self):
        from dataclasses import replace

        from UI.model.feature_graph import Feature, FeatureGraph
        from UI.model.form_bridge_output import FORM_BRIDGE_OUTPUT_KIND
        from test_form_bridge import native

        _,a,b,request=repair_fixture()
        calm=replace(a,parameters={key:value for key,value in a.parameters.items() if key!='offsets_uv'})
        output=Feature.create('Published bridge',FORM_BRIDGE_OUTPUT_KIND,{},request.id)
        original=FeatureGraph([calm,b,request,output])
        self.assertIn(output.id,original.results)
        blocked=original.replacing(a)
        self.assertTrue({request.id,output.id}.issubset(blocked.blocked))
        self.manager.install_parametric_graph(blocked,allow_empty=True,reset_history=True)

        def act(pane,buttons,output_check):
            self.assertTrue(output_check.isChecked())
            self.assertFalse(output_check.isEnabled())
            repair=pane.findChild(QtWidgets.QPushButton,'formBridgeRepairTangent')
            self.assertFalse(repair.isHidden())
            self.assertEqual(self.manager.parametric_graph.to_data(),blocked.to_data())
            repair.click()
            ok=buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.assertTrue(ok.isEnabled())
            ok.click()

        self.assertTrue(self.host.run_review(act,edit_id=request.id))
        fixed=self.manager.parametric_graph
        self.assertEqual([step.id for step in fixed.features],[a.id,b.id,request.id,output.id])
        self.assertEqual(fixed.feature_step(output.id),output)
        self.assertFalse(fixed.blocked)
        self.assertLess(native(fixed,request).Value(.5,.3).Distance(native(fixed,output).Value(.5,.3)),1.e-9)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.parametric_graph.to_data(),blocked.to_data())
