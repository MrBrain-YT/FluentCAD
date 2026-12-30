"""Actual saved T shell appears once and open-shell inspection counts native seams."""
from unittest import TestCase
from unittest.mock import patch
from PySide6 import QtTest,QtWidgets
import test_native_form_chain_chart_pick as native
from test_form_t_junction import fixture


class NativeFormTJunctionSceneTest(TestCase):
    setUp=native.NativeFormChainChartPickTest.setUp

    def test_native_finished_shell_hides_three_originals_and_reports_three_shared_seams(self):
        graph,support,sources,step=fixture();state=graph.inserting(len(graph.features),[step])
        self.assertIsNot(self.manager.install_parametric_graph(state,allow_empty=True,reset_history=True),False)
        state=self.manager.parametric_graph;scene=self.owner.surface_body_scene
        actor=scene.actors[step.id];self.assertTrue(actor.GetVisibility())
        self.assertTrue(all(not scene.actors[item.id].GetVisibility() for item in sources))
        body=state.results[step.id];basis=state.results[support.id];focus=body.shell.center()
        camera=self.plotter.camera;camera.SetFocalPoint(*tuple(focus));camera.SetPosition(*tuple(focus+basis.z_dir*90.));camera.SetViewUp(*tuple(basis.y_dir));camera.parallel_projection=True;camera.parallel_scale=14.
        self.plotter.reset_camera_clipping_range();self.plotter.render();QtTest.QTest.qWait(100)
        before=state.to_data();calls=[]
        def message(parent,title,details,*args):
            calls.append(details)
            wire=self.plotter.actors['sewn-shell-open-edge-inspection'];self.assertFalse(wire.GetPickable());return QtWidgets.QMessageBox.Ok
        with patch.object(QtWidgets.QMessageBox,'information',side_effect=message):
            self.assertTrue(self.owner.inspect_open_shell(step.id))
        self.assertEqual(len(calls),1);self.assertEqual(calls[0],self.owner.shell_language.text('{faces} faces, {seams} shared seams, {edges} open boundary edges.').format(faces=3,seams=3,edges=7))
        self.assertNotIn('sewn-shell-open-edge-inspection',self.plotter.actors);self.assertEqual(self.manager.parametric_graph.to_data(),before)
