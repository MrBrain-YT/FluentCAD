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

    def test_selected_saved_plane_corner_marks_original_world_point_then_clears(self):
        graph, _, plane, output = plane_graph()
        face = graph.results[output.id].face
        sides = _chart_boundary_edges(face)
        edge = sides['v-']
        corner, = (vertex for vertex in edge.vertices() if any(vertex.is_same(end) for end in sides['u+'].vertices()))
        builder = BRep_Builder()
        builder.UpdateEdge(edge.wrapped, 1.e-4)
        builder.UpdateVertex(corner.wrapped, 2.e-4)

        def drive(selector, result):
            pane = self.owner.panel_inputs.active_dialog
            measured = pane.findChild(QtWidgets.QComboBox, 'formBodyPreflightFinding')
            self.assertEqual(measured.count(), 3)
            measured.setCurrentIndex(1)
            self.assertIn('0.0001 мм', result.text())
            self.assertIn('Подсвечены границы готового результата', result.text())
            mark = self.plotter.actors[FormBridgeQuiltRejectionPreview.name]
            self.assertFalse(mark.GetPickable())
            self.assertEqual(mark.mapper.dataset.n_lines, 1)
            self.assertNotIn(FormBodyMarksPreview.point_name, self.plotter.actors)
            measured.setCurrentIndex(2)
            self.assertIn('0.0002 мм', result.text())
            point = self.plotter.actors[FormBodyMarksPreview.point_name]
            self.assertFalse(point.GetPickable())
            self.assertLess((cad.Vector(*point.mapper.dataset.points[0]) - corner.center()).length, 2.e-7)
            selector.setCurrentIndex(selector.findData(plane.id))
            self.assertNotIn(FormBodyMarksPreview.point_name, self.plotter.actors)

        self.choose(graph, output.id, drive)

    def test_saved_plane_reports_source_damage_with_original_not_result_caption(self):
        graph, _, plane, output = plane_graph()
        side = _chart_boundary_edges(graph.results[plane.id].face)['v-']
        BRep_Builder().UpdateEdge(side.wrapped, 1.e-4)

        def drive(selector, result):
            self.assertIn('Подсвечены исходные границы', result.text())
            self.assertNotIn('Подсвечены границы готового результата', result.text())
            pane = self.owner.panel_inputs.active_dialog
            measured = pane.findChild(QtWidgets.QComboBox, 'formBodyPreflightFinding')
            measured.setCurrentIndex(1)
            self.assertIn(plane.name, result.text())
            self.assertIn('Подсвечены исходные границы', result.text())
            self.assertNotIn('Подсвечены границы готового результата', result.text())

        self.choose(graph, output.id, drive)

    def test_face_tolerance_highlight_uses_actual_saved_owner_and_no_boundary_claim(self):
        from OCP.BRep import BRep_Tool
        graph, _, plane, output = plane_graph()
        native = graph.results[output.id].face
        BRep_Builder().UpdateFace(native.wrapped, 1.e-4)
        BRep_Builder().UpdateEdge(_chart_boundary_edges(native)['u+'].wrapped, 2.e-4)
        name = FormBridgeQuiltRejectionPreview.face_name + ':' + output.id
        source_name = FormBridgeQuiltRejectionPreview.face_name + ':' + plane.id

        def drive(selector, result):
            pane = self.owner.panel_inputs.active_dialog
            measured = pane.findChild(QtWidgets.QComboBox, 'formBodyPreflightFinding')
            self.assertEqual(measured.count(), 3)
            self.assertIn(name, self.plotter.actors)
            self.assertNotIn(source_name, self.plotter.actors)
            self.assertIn('Выделены грани сохранённого результата', result.text())
            measured.setCurrentIndex(1)
            self.assertIn('0.0002 мм', result.text())
            self.assertNotIn(name, self.plotter.actors)
            self.assertIn(FormBridgeQuiltRejectionPreview.name, self.plotter.actors)
            measured.setCurrentIndex(2)
            self.assertIn('Допуск грани', measured.currentText())
            self.assertIn('0.0001 мм', result.text())
            self.assertIn('Выделены грани сохранённого результата', result.text())
            self.assertNotIn(FormBridgeQuiltRejectionPreview.name, self.plotter.actors)
            self.assertNotIn(FormBodyMarksPreview.point_name, self.plotter.actors)
            actor = self.plotter.actors[name]
            self.assertFalse(actor.GetPickable())
            self.assertFalse(actor.GetUseBounds())
            self.assertGreater(actor.mapper.dataset.n_cells, 0)
            for vertex in native.vertices():
                self.assertLess(min((cad.Vector(*map(float, point)) - vertex.center()).length
                                     for point in actor.mapper.dataset.points), 1.e-5)
            selector.setCurrentIndex(selector.findData(plane.id))
            self.assertNotIn(name, self.plotter.actors)
            self.assertNotIn(source_name, self.plotter.actors)
            self.assertIn('с четырьмя проверенными сторонами', result.text())
            selector.setCurrentIndex(selector.findData(output.id))
            self.assertIn(name, self.plotter.actors)

        self.choose(graph, output.id, drive)
        self.assertNotIn(name, self.plotter.actors)
        self.assertEqual(BRep_Tool.Tolerance_s(native.wrapped), 1.e-4)

    def test_quilt_native_face_finding_marks_only_saved_chart_and_not_original_editor(self):
        graph, first, last, bridge, quilt = finished()
        body = graph.results[quilt.id]
        BRep_Builder().UpdateFace(body.source_faces[0].wrapped, 1.e-4)
        BRep_Builder().UpdateFace(body.source_faces[2].wrapped, 2.e-4)
        BRep_Builder().UpdateEdge(_chart_boundary_edges(body.source_faces[1])['u+'].wrapped, 3.e-4)
        prefix = FormBridgeQuiltRejectionPreview.face_name + ':'
        first_name, last_name = prefix + first.id, prefix + last.id

        def drive(selector, result):
            pane = self.owner.panel_inputs.active_dialog
            measured = pane.findChild(QtWidgets.QComboBox, 'formBodyPreflightFinding')
            edit = pane.findChild(QtWidgets.QPushButton, 'formBodyPreflightOpenOriginal')
            self.assertEqual(measured.count(), 4)
            self.assertTrue({first_name, last_name} <= self.plotter.actors.keys())
            self.assertNotIn(prefix + bridge.id, self.plotter.actors)
            self.assertTrue(edit.isHidden())
            self.assertIn('Выделены грани сохранённого результата', result.text())
            for step, actor_name, actual in ((first, first_name, body.source_faces[0]),
                                            (last, last_name, body.source_faces[2])):
                index = next(i for i in range(1, measured.count()) if step.name in measured.itemText(i)
                             and 'Допуск грани' in measured.itemText(i))
                measured.setCurrentIndex(index)
                self.assertEqual({key for key in self.plotter.actors if key.startswith(prefix)}, {actor_name})
                self.assertNotIn(FormBridgeQuiltRejectionPreview.name, self.plotter.actors)
                self.assertTrue(edit.isHidden())
                actor = self.plotter.actors[actor_name]
                self.assertFalse(actor.GetPickable())
                self.assertFalse(actor.GetUseBounds())
                for vertex in actual.vertices():
                    self.assertLess(min((cad.Vector(*map(float, p)) - vertex.center()).length
                                        for p in actor.mapper.dataset.points), 1.e-5)
            seam_index = next(i for i in range(1, measured.count()) if '+U' in measured.itemText(i))
            measured.setCurrentIndex(seam_index)
            self.assertFalse(any(key.startswith(prefix) for key in self.plotter.actors))
            self.assertIn(FormBridgeQuiltRejectionPreview.name, self.plotter.actors)
            self.assertIn('0.0003 мм', result.text())
            self.assertIn('Подсвечены границы готового результата', result.text())
            selector.setCurrentIndex(selector.findData(bridge.id))
            self.assertFalse(any(key.startswith(prefix) for key in self.plotter.actors))
            self.assertNotIn(FormBridgeQuiltRejectionPreview.name, self.plotter.actors)
            self.assertIn('можно собрать открытую оболочку', result.text())

        self.choose(graph, quilt.id, drive)
        self.assertFalse(any(key.startswith(prefix) for key in self.plotter.actors))
