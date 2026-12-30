"""Hosted Russian Form T creation and split-edge repair using actual saved native topology."""
from unittest import TestCase
import numpy as np
from OCP.BRep import BRep_Builder
from PySide6 import QtCore,QtTest,QtWidgets
from UI.main.form_body_marks_preview import FormBodyMarksPreview
from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview
from UI.model.form_t_junction import FORM_T_JUNCTION_KIND,t_finding_path
from UI.model.form_body_preflight import inspect_form_body
from test_form_t_junction import fixture,shared_edge
import test_native_form_chain_chart_pick as native


class NativeFormTJunctionDialogTest(TestCase):
    setUp=native.NativeFormChainChartPickTest.setUp
    click_world=native.NativeFormChainChartPickTest.click_world

    def install(self,graph,support,sources):
        self.assertIsNot(self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True),False)
        graph=self.manager.parametric_graph;basis=graph.results[support.id]
        points=[graph.results[x.id].face.center() for x in sources];focus=sum(points[1:],points[0])/len(points)
        camera=self.plotter.camera;camera.SetFocalPoint(*tuple(focus));camera.SetPosition(*tuple(focus+basis.z_dir*90.));camera.SetViewUp(*tuple(basis.y_dir));camera.parallel_projection=True;camera.parallel_scale=14.
        self.window.resize(1260,900);self.plotter.reset_camera_clipping_range();self.plotter.render();QtTest.QTest.qWait(120)
        return graph

    def review(self,operation,callback,expected):
        errors=[]
        def drive():
            pane=self.owner.panel_inputs.active_dialog
            if pane is None:QtCore.QTimer.singleShot(30,drive);return
            try:callback(pane,self.owner.operation_panel.hosted_buttons[2])
            except BaseException as error:errors.append(error);pane.reject()
        QtCore.QTimer.singleShot(0,drive);result=operation()
        if errors:raise errors[0]
        self.assertEqual(result,expected);self.assertIsNone(self.owner.panel_inputs.active_dialog)
        self.assertNotIn('form-t-junction-preview',self.plotter.actors);self.assertNotIn('form-t-junction-seams',self.plotter.actors)
        self.assertNotIn(FormBodyMarksPreview.line_name,self.plotter.actors);self.assertNotIn(FormBridgeQuiltRejectionPreview.name,self.plotter.actors)

    def test_native_role_picks_preview_cancel_apply_one_undo_and_distinct_source_identity(self):
        graph,support,sources,junction=fixture('u+');graph=self.install(graph,support,sources);before=graph.to_data();scene=self.owner.surface_body_scene
        def scenario(pane,buttons,apply):
            self.assertEqual(pane.objectName(),'formTJunctionTool');self.assertEqual(pane.windowTitle(),'Завершить Т-соединение формы…')
            combos=[pane.findChild(QtWidgets.QComboBox,f'formTJunctionChart{i+1}') for i in range(3)]
            picks=[pane.findChild(QtWidgets.QPushButton,f'formTJunctionPick{i+1}') for i in range(3)]
            review=pane.findChild(QtWidgets.QPushButton,'reviewFormTJunction');status=pane.findChild(QtWidgets.QLabel,'formTJunctionStatus');accept=buttons.button(QtWidgets.QDialogButtonBox.Ok)
            self.assertFalse(review.isEnabled());self.assertFalse(accept.isEnabled())
            for i,source in enumerate(sources):
                QtTest.QTest.mouseClick(picks[i],QtCore.Qt.LeftButton);self.assertTrue(picks[i].isChecked());self.assertTrue(self.manager.interaction_locked)
                self.click_world(graph.results[source.id].face.position_at(.5,.5))
                self.assertEqual(combos[i].currentData(),source.id);self.assertFalse(picks[i].isChecked());self.assertFalse(self.manager.interaction_locked)
            self.assertTrue(review.isEnabled());combos[2].setCurrentIndex(combos[2].findData(sources[1].id));self.assertFalse(review.isEnabled())
            combos[2].setCurrentIndex(combos[2].findData(sources[2].id));self.assertTrue(review.isEnabled());review.click()
            self.assertTrue(accept.isEnabled(),status.text());self.assertIn('поверхностей — 3',status.text());self.assertIn('общих швов — 3',status.text());self.assertIn('свободных рёбер — 7',status.text())
            self.assertTrue(all(not scene.actors[s.id].GetVisibility() for s in sources));self.assertFalse(self.plotter.actors['form-t-junction-preview'].GetPickable());self.assertFalse(self.plotter.actors['form-t-junction-seams'].GetPickable())
            self.assertEqual(self.manager.parametric_graph.to_data(),before)
            # Changing role invalidates the previously approved native shell.
            combos[2].setCurrentIndex(0);self.assertFalse(accept.isEnabled());self.assertNotIn('form-t-junction-preview',self.plotter.actors)
            combos[2].setCurrentIndex(combos[2].findData(sources[2].id));review.click();self.assertTrue(accept.isEnabled(),status.text())
            if apply:accept.click()
            else:buttons.button(QtWidgets.QDialogButtonBox.Cancel).click()
        self.review(self.owner.open_form_t_junction,lambda pane,buttons:scenario(pane,buttons,False),False)
        self.assertEqual(self.manager.parametric_graph.to_data(),before);self.assertTrue(all(scene.actors[s.id].GetVisibility() for s in sources));self.assertFalse(self.manager.graph_undo)
        self.review(self.owner.open_form_t_junction,lambda pane,buttons:scenario(pane,buttons,True),True)
        applied=self.manager.parametric_graph;step,=[x for x in applied.features if x.kind==FORM_T_JUNCTION_KIND]
        self.assertEqual(step.parameters,{'owners':[x.id for x in sources],'direction':'u+'});self.assertTrue(inspect_form_body(applied,step.id).passed)
        self.assertEqual(len(self.manager.graph_undo),1);self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.parametric_graph.to_data(),before)

    def test_repair_body_selects_actual_saved_atomic_segments_not_whole_long_donor(self):
        graph,support,sources,step=fixture();state=graph.inserting(len(graph.features),[step]);state=self.install(state,support,sources)
        body=state.results[step.id];BRep_Builder().UpdateEdge(shared_edge(body,1).wrapped,1.e-4);BRep_Builder().UpdateEdge(shared_edge(body,2).wrapped,7.e-5)
        report=inspect_form_body(state,step.id);self.assertEqual(len(report.findings),2);before=state.to_data()
        def inspect(pane,buttons):
            self.assertEqual(pane.objectName(),'formBodyPreflightTool');result=pane.findChild(QtWidgets.QLabel,'formBodyPreflightResult');findings=pane.findChild(QtWidgets.QComboBox,'formBodyPreflightFinding')
            editor=pane.findChild(QtWidgets.QPushButton,'formBodyPreflightOpenOriginal');self.assertEqual(findings.count(),3);self.assertFalse(editor.isVisible())
            for index,finding in enumerate(report.findings,1):
                findings.setCurrentIndex(index)
                self.assertFalse(editor.isVisible());self.assertNotIn(FormBridgeQuiltRejectionPreview.name,self.plotter.actors)
                actor=self.plotter.actors[FormBodyMarksPreview.line_name];self.assertFalse(actor.GetPickable());mesh=actor.GetMapper().GetInput()
                path=t_finding_path(body,finding);self.assertEqual(mesh.GetNumberOfPoints(),len(path));self.assertTrue(np.allclose([mesh.GetPoint(i) for i in range(mesh.GetNumberOfPoints())],path,rtol=0.,atol=2.e-6))
                self.assertIn('Подсвечены точные участки сохранённого Т-соединения',result.text())
            findings.setCurrentIndex(0);self.assertEqual(self.plotter.actors[FormBodyMarksPreview.line_name].GetMapper().GetInput().GetNumberOfPoints(),66)
            buttons.button(QtWidgets.QDialogButtonBox.Close).click()
        self.review(lambda:self.owner.open_form_body_preflight(feature_id=step.id),inspect,True)
        self.assertEqual(self.manager.parametric_graph.to_data(),before);self.assertFalse(self.manager.graph_undo)

    def test_clean_and_single_bad_half_restore_visibility_and_remove_marks(self):
        graph,support,sources,step=fixture();state=graph.inserting(len(graph.features),[step]);state=self.install(state,support,sources)
        body=state.results[step.id];scene=self.owner.surface_body_scene
        baseline_visibility={key:bool(actor.GetVisibility()) for key,actor in scene.actors.items()}
        before=state.to_data()
        def clean(pane,buttons):
            self.assertIn('поверхностей — 3',pane.findChild(QtWidgets.QLabel,'formBodyPreflightResult').text())
            self.assertEqual(pane.findChild(QtWidgets.QComboBox,'formBodyPreflightFinding').count(),0)
            self.assertNotIn(FormBodyMarksPreview.line_name,self.plotter.actors)
            buttons.button(QtWidgets.QDialogButtonBox.Close).click()
        self.review(lambda:self.owner.open_form_body_preflight(feature_id=step.id),clean,True)
        bad,healthy=shared_edge(body,1),shared_edge(body,2)
        BRep_Builder().UpdateEdge(bad.wrapped,1.e-4)
        report=inspect_form_body(state,step.id);self.assertEqual(len(report.findings),1)
        finding=report.findings[0];self.assertEqual({side.feature_id for side in finding.boundaries},{sources[0].id,sources[1].id})
        junction,=(vertex for vertex in bad.vertices() if any(vertex.is_same(other) for other in healthy.vertices()))
        def inspect(pane,buttons):
            selector=pane.findChild(QtWidgets.QComboBox,'formBodyPreflightFinding');self.assertEqual(selector.count(),2);selector.setCurrentIndex(1)
            actor=self.plotter.actors[FormBodyMarksPreview.line_name];points=actor.GetMapper().GetInput()
            self.assertEqual(points.GetNumberOfPoints(),33)
            self.assertTrue(np.allclose([points.GetPoint(i) for i in range(33)],t_finding_path(body,finding),rtol=0.,atol=2.e-6))
            endpoints=[points.GetPoint(0),points.GetPoint(32)]
            self.assertTrue(any(np.allclose(p,tuple(junction.center()),rtol=0.,atol=2.e-6) for p in endpoints))
            other,=(v for v in healthy.vertices() if not v.is_same(junction))
            self.assertTrue(all(not np.allclose(p,tuple(other.center()),rtol=0.,atol=2.e-6) for p in endpoints))
            buttons.button(QtWidgets.QDialogButtonBox.Close).click()
        self.review(lambda:self.owner.open_form_body_preflight(feature_id=step.id),inspect,True)
        self.assertEqual({key:bool(actor.GetVisibility()) for key,actor in scene.actors.items()},baseline_visibility)
        self.assertEqual(state.to_data(),before)
