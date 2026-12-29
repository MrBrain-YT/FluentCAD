"""Repair Body reports stored failures and cleans overlays without editing history."""
from unittest import TestCase
from unittest.mock import patch

import build123d as cad
from OCP.BRep import BRep_Builder
from PySide6 import QtCore, QtWidgets

from UI.main.form_body_marks_preview import FormBodyMarksPreview
from UI.main.form_bridge_quilt_preview import FormBridgeQuiltRejectionPreview
from UI.main.form_bridge_risk_preview import FormBridgeRiskPreview
from UI.main.form_plane_risk_preview import FormPlaneRiskPreview
from UI.model.form_bridge_quilt import _chart_boundary_edges
from test_form_body_preflight import finished
from test_form_body_plane_preflight import plane_graph
from test_form_box_preflight import box_graph
from test_form_bridge_repair import repair_fixture
import test_form_bridge_finish_surface as hosted


class FormBodyPreflightDialogTest(TestCase):
    setUpClass=classmethod(hosted.FormBridgeFinishSurfaceTest.setUpClass.__func__)
    setUp=hosted.FormBridgeFinishSurfaceTest.setUp

    def choose(self, graph, identity, drive):
        self.manager.install_parametric_graph(graph,allow_empty=True,reset_history=True)
        self.scene.sync(graph)
        camera=tuple(self.plotter.camera_position)
        errors=[]

        def run():
            pane=self.owner.panel_inputs.active_dialog
            try:
                self.assertEqual(pane.objectName(),'formBodyPreflightTool')
                selector=pane.findChild(QtWidgets.QComboBox,'formBodyPreflightFeature')
                result=pane.findChild(QtWidgets.QLabel,'formBodyPreflightResult')
                buttons=self.owner.operation_panel.hosted_buttons[2]
                self.assertEqual(buttons.standardButtons(),QtWidgets.QDialogButtonBox.Close)
                self.assertEqual(selector.currentData(),identity)
                drive(selector,result)
                self.assertEqual(tuple(self.plotter.camera_position),camera)
                buttons.button(QtWidgets.QDialogButtonBox.Close).click()
            except BaseException as error:
                errors.append(error)
                if pane is not None:
                    pane.reject()

        before=graph.to_data()
        QtCore.QTimer.singleShot(0,run)
        with patch.object(self.manager,'install_parametric_graph',side_effect=AssertionError('Repair review may not install a graph')):
            delivered=self.owner.open_form_body_preflight(feature_id=identity)
        if errors:
            raise errors[0]
        self.assertTrue(delivered)
        self.assertEqual(self.manager.parametric_graph.to_data(),before)
        self.assertFalse(self.manager.graph_undo)
        self.assertNotIn(FormBridgeQuiltRejectionPreview.name,self.plotter.actors)
        self.assertNotIn(FormBridgeRiskPreview.name,self.plotter.actors)
        self.assertNotIn(FormPlaneRiskPreview.name,self.plotter.actors)
        self.assertNotIn(FormBodyMarksPreview.point_name,self.plotter.actors)
        self.assertNotIn(FormBodyMarksPreview.line_name,self.plotter.actors)

    def test_bad_saved_seam_points_to_both_owners_and_a_healthy_draft_stays_read_only(self):
        graph,first,last,bridge,quilt=finished()
        shape=graph.results[quilt.id]
        builder=BRep_Builder()
        builder.UpdateEdge(_chart_boundary_edges(shape.source_faces[0])['u+'].wrapped,1.e-4)
        builder.UpdateEdge(_chart_boundary_edges(shape.source_faces[2])['u+'].wrapped,2.e-4)

        def drive(selector,result):
            self.assertIn('превышен допуск',result.text())
            self.assertIn('+U',result.text())
            self.assertIn('−U',result.text())
            self.assertIn(first.name,result.text())
            self.assertIn(bridge.name,result.text())
            actor=self.plotter.actors[FormBridgeQuiltRejectionPreview.name]
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
            self.assertEqual(actor.GetMapper().GetInput().GetNumberOfLines(),2)
            pane=self.owner.panel_inputs.active_dialog
            measured=pane.findChild(QtWidgets.QComboBox,'formBodyPreflightFinding')
            self.assertEqual(measured.count(),3)
            measured.setCurrentIndex(1)
            self.assertIn('0.0002 мм',result.text())
            self.assertEqual(self.plotter.actors[FormBridgeQuiltRejectionPreview.name]
                             .GetMapper().GetInput().GetNumberOfLines(),1)
            measured.setCurrentIndex(2)
            self.assertIn('0.0001 мм',result.text())
            self.assertIn(first.name,result.text())
            selector.setCurrentIndex(selector.findData(bridge.id))
            self.assertIn('можно собрать открытую оболочку',result.text())
            self.assertNotIn(FormBridgeQuiltRejectionPreview.name,self.plotter.actors)
            selector.setCurrentIndex(selector.findData(quilt.id))
            self.assertIn(FormBridgeQuiltRejectionPreview.name,self.plotter.actors)

        self.choose(graph,quilt.id,drive)

    def test_blocked_curvature_reports_exact_bound_and_clears_risk_after_switching(self):
        graph,_,_,_,good=finished()
        _,first,last,bad=repair_fixture()
        graph=graph.inserting(len(graph.features),[first,last,bad])
        self.assertIn(bad.id,graph.blocked)

        def drive(selector,result):
            self.assertIn('0,85',result.text())
            self.assertIn('не означает',result.text())
            actor=self.plotter.actors[FormBridgeRiskPreview.name]
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
            self.assertGreater(actor.GetMapper().GetInput().GetNumberOfLines(),0)
            selector.setCurrentIndex(selector.findData(good.id))
            self.assertIn('Сохранённая оболочка проверена',result.text())
            self.assertNotIn(FormBridgeRiskPreview.name,self.plotter.actors)

        self.choose(graph,bad.id,drive)

    def test_plane_source_and_linked_output_have_separate_verified_diagnostics(self):
        graph,_,plane,output=plane_graph()
        BRep_Builder().UpdateEdge(_chart_boundary_edges(graph.results[output.id].face)['v-'].wrapped,1.e-4)

        def drive(selector,result):
            self.assertIn('превышен допуск',result.text())
            self.assertIn('−V',result.text())
            actor=self.plotter.actors[FormBridgeQuiltRejectionPreview.name]
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
            self.assertEqual(actor.GetMapper().GetInput().GetNumberOfLines(),1)
            selector.setCurrentIndex(selector.findData(plane.id))
            self.assertNotIn(FormBridgeQuiltRejectionPreview.name,self.plotter.actors)
            self.assertNotIn(FormPlaneRiskPreview.name,self.plotter.actors)
            self.assertIn('с четырьмя проверенными сторонами',result.text())
            selector.setCurrentIndex(selector.findData(output.id))
            self.assertIn(FormBridgeQuiltRejectionPreview.name,self.plotter.actors)

        self.choose(graph,output.id,drive)

    def test_closed_box_locates_actual_two_owner_seam_and_corner_then_clears(self):
        graph,_,_,_,good=finished()
        _,box=box_graph(shared=True)
        graph=graph.inserting(len(graph.features),[box])
        body=graph.results[box.id].solids()[0]
        seam=next(edge for edge in body.edges() if abs(edge.position_at(.5).X-7.)<1.e-8
                  and abs(edge.position_at(.5).Y-8.)<1.e-8)
        corner=next(vertex for vertex in body.vertices() if (vertex.center()-cad.Vector(7.,8.,9.)).length<1.e-8)
        builder=BRep_Builder()
        builder.UpdateEdge(seam.wrapped,1.e-4)
        builder.UpdateVertex(corner.wrapped,1.e-4)

        def drive(selector,result):
            self.assertIn('превышен допуск на шве или в углу',result.text())
            for sign in ('-X','-Y','-Z'):
                self.assertIn(sign,result.text())
            line=self.plotter.actors[FormBridgeQuiltRejectionPreview.name]
            points=self.plotter.actors[FormBodyMarksPreview.point_name]
            for actor in (line,points):
                self.assertFalse(actor.GetPickable())
                self.assertFalse(actor.GetUseBounds())
            self.assertEqual(line.GetMapper().GetInput().GetNumberOfLines(),1)
            position=points.GetMapper().GetInput().GetPoint(0)
            self.assertEqual(tuple(position),(7.,8.,9.))
            pane=self.owner.panel_inputs.active_dialog
            measured=pane.findChild(QtWidgets.QComboBox,'formBodyPreflightFinding')
            self.assertFalse(measured.isHidden())
            self.assertEqual(measured.count(),3)
            self.assertIn('угла',measured.itemText(1))
            self.assertIn('шва',measured.itemText(2))
            measured.setCurrentIndex(1)
            self.assertNotIn(FormBridgeQuiltRejectionPreview.name,self.plotter.actors)
            self.assertIn(FormBodyMarksPreview.point_name,self.plotter.actors)
            self.assertIn('0.0001 мм',result.text())
            self.assertIn('0.000005 мм',result.text())
            measured.setCurrentIndex(2)
            self.assertIn(FormBridgeQuiltRejectionPreview.name,self.plotter.actors)
            self.assertNotIn(FormBodyMarksPreview.point_name,self.plotter.actors)
            selector.setCurrentIndex(selector.findData(good.id))
            self.assertIn('Сохранённая оболочка проверена',result.text())
            self.assertNotIn(FormBridgeQuiltRejectionPreview.name,self.plotter.actors)
            self.assertNotIn(FormBodyMarksPreview.point_name,self.plotter.actors)
            self.assertTrue(measured.isHidden())
            selector.setCurrentIndex(selector.findData(box.id))
            self.assertEqual(measured.currentIndex(),0)
            self.assertIn(FormBodyMarksPreview.point_name,self.plotter.actors)
            self.assertIn(FormBridgeQuiltRejectionPreview.name,self.plotter.actors)

        self.choose(graph,box.id,drive)
