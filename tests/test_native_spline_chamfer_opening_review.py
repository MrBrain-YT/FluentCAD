"""Mouse-pick both finite surfaces and review safe replacements for FCAD841."""
from unittest import TestCase

from PySide6 import QtCore,QtTest,QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.sketch_lost_projections import lost_projections
from UI.model.spline_section_boundary_identity import SPLINE_SECTION_BOUNDARY_IDENTITY
from UI.model.spline_section_endpoint_owners import SPLINE_SECTION_ENDPOINT_OWNERS
from UI.model.spline_section_outer_chamfer import SPLINE_SECTION_OUTER_CHAMFER
import test_native_bounded_spline_endpoint_review as prior
from test_exact_spline_bounded_opening_links import arguments,make
from test_exact_spline_chamfer_opening_links import setup


class NativeSplineChamferOpeningReviewTest(TestCase):
    setUp=prior.NativeBoundedSplineEndpointReviewTest.setUp
    cleanup_sketch=prior.NativeBoundedSplineEndpointReviewTest.cleanup_sketch
    click_world=prior.NativeBoundedSplineEndpointReviewTest.click_world
    choose=prior.NativeBoundedSplineEndpointReviewTest.choose
    hit=prior.NativeBoundedSplineEndpointReviewTest.hit
    click_row=prior.NativeBoundedSplineEndpointReviewTest.click_row

    def install(self,graph,receiver):
        self.manager.install_parametric_graph(graph,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position=[(4.,3.,24.),(4.,3.,0.),(0.,1.,0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale=6.5
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        return self.manager.history_edit_graph

    def open_tool(self,first,second,*,repair_id=None):
        self.owner.choose_sketch_link_source=lambda _kind,title,allowed=None:self.choose(
            second.id if title in ('Выберите второе тело','Выберите второе твёрдое тело') else first.id,allowed)
        self.assertTrue(self.owner.start_sketch_surface_projection(face_pair=True,repair_id=repair_id),
                        self.window.statusBar().currentMessage())
        session=self.manager.sketch_modifier
        panel=self.owner.sketch_modifier_panel
        if repair_id is None:
            exact=panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactSplineSpline')
            self.assertIsNotNone(exact)
            QtTest.QTest.mouseClick(exact,QtCore.Qt.LeftButton)
            self.assertTrue(exact.isChecked())
        self.assertFalse(panel.apply_button.isEnabled())
        self.assertEqual((session.source_id,session.target_id),(first.id,second.id))
        return panel,session

    def pick_pair(self,graph,first,second,session):
        _,original,_,source_index,_,other,_,target_index=arguments(graph,first,second)
        self.hit(original,source_index,(.70,.29))
        self.assertEqual(session.source,source_index,self.window.statusBar().currentMessage())
        self.hit(other,target_index,(.65,.24))

    def test_native_authoring_does_not_pick_the_hole_or_the_missing_corner(self):
        graph,_,_,first,second,receiver=setup()
        graph=self.install(graph,receiver)
        before=graph.to_data()
        panel,session=self.open_tool(first,second)
        _,original,_,source_index,_,_,_,_=arguments(graph,first,second)
        for uv in ((.33,.59),(.14,.23)):
            with self.subTest(removed_uv=uv):
                self.hit(original,source_index,uv)
                self.assertIsNone(session.source,self.window.statusBar().currentMessage())
                self.assertFalse(session.preview_links)
                self.assertFalse(panel.apply_button.isEnabled())
        self.pick_pair(graph,first,second,session)
        self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
        record=session.preview_link
        self.assertTrue(all(record[SPLINE_SECTION_OUTER_CHAMFER]))
        self.assertEqual(len(record[SPLINE_SECTION_BOUNDARY_IDENTITY][0]),1)
        review=panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(),2)
        camera=self.plotter.camera_position
        for index in (0,1):
            self.click_row(review,index)
            self.assertIn('скошенное внешнее ребро',review.note.text())
            self.assertIn('отверстие 1: прямое ребро',review.note.text())
            self.assertEqual(len(session.spline_endpoint_witness.actors),4)
            self.assertTrue(all(not actor.GetPickable() for actor in session.spline_endpoint_witness.actors))
            self.assertEqual(self.plotter.camera_position,camera)
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        result=self.manager.history_edit_graph
        saved,=result.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved[SPLINE_SECTION_ENDPOINT_OWNERS],record[SPLINE_SECTION_ENDPOINT_OWNERS])
        self.assertEqual(len(result.results[receiver.id].linked_edges),2)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(session.spline_endpoint_witness.actors)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)

    def test_native_repair_cannot_preview_an_alternate_hole_before_confirm(self):
        graph,original,alternate,first,second,receiver=setup()
        record,_=make(graph,first,second)
        graph.edit(receiver.id,parameters={'entities':[],'links':[record]})
        graph.edit(first.id,input_id=alternate.id)
        self.assertTrue(lost_projections(graph,receiver.id))
        graph=self.install(graph,receiver)
        before=graph.to_data()
        wrong,session=self.open_tool(first,second,repair_id=record['id'])
        self.pick_pair(graph,first,second,session)
        self.assertIsNotNone(session.face)
        self.assertFalse(session.preview_links)
        self.assertFalse(session.spline_endpoint_witness.actors)
        self.assertFalse(wrong.apply_button.isEnabled())
        self.assertIn('исходные рёбра отверстия',self.window.statusBar().currentMessage())
        self.assertFalse(session.confirm())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(wrong.done_button,QtCore.Qt.LeftButton)

        panel,session=self.open_tool(original,second,repair_id=record['id'])
        self.pick_pair(graph,original,second,session)
        self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
        self.assertEqual(session.preview_link[SPLINE_SECTION_ENDPOINT_OWNERS],record[SPLINE_SECTION_ENDPOINT_OWNERS])
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        repaired=self.manager.history_edit_graph
        self.assertFalse(lost_projections(repaired,receiver.id))
        link,=repaired.feature_step(receiver.id).parameters['links']
        self.assertEqual(link['source_id'],original.id)
        self.assertEqual(link['id'],record['id'])
        self.assertEqual(len(repaired.results[receiver.id].linked_edges),2)
