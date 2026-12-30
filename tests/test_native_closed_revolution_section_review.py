"""Actual face selection and a single purple anchor for a closed native spline."""
from unittest import TestCase
import math
import build123d as cad
from PySide6 import QtTest,QtWidgets
from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.tracked_closed_revolution_section import TRACKED_CLOSED_REVOLUTION_SECTION,CLOSED_REVOLUTION_ANCHOR
from UI.model.tracked_generic_trim_sections import GENERIC_TRIM_ENDPOINTS
from UI.model.snapshot import load_snapshot,save_snapshot
import test_native_multi_opening_trim_review as hosted
from test_tracked_closed_revolution_section import fixture,select


class NativeClosedRevolutionSectionReviewTest(TestCase):
    setUp=hosted.NativeMultiOpeningTrimReviewTest.setUp
    cleanup_sketch=hosted.NativeMultiOpeningTrimReviewTest.cleanup_sketch
    click_world=hosted.NativeMultiOpeningTrimReviewTest.click_world
    choose=hosted.NativeMultiOpeningTrimReviewTest.choose
    point_at_row=hosted.NativeMultiOpeningTrimReviewTest.point_at_row

    def test_native_closed_spline_review_has_seam_not_fake_start_end_then_apply_reopen(self):
        graph,source,target,sketch,_,_=fixture()
        self.window.resize(1220,850);self.manager.install_parametric_graph(graph,reset_history=True)
        self.owner.edit_project_sketch(sketch)
        self.plotter.camera_position=[(17.,8.,17.),(2.,0.,3.5),(0.,0.,1.)]
        self.plotter.enable_parallel_projection();self.plotter.camera.parallel_scale=10.
        self.plotter.reset_camera_clipping_range();self.plotter.render();QtTest.QTest.qWait(120)
        self.owner.choose_sketch_link_source=lambda _kind,title,allowed=None:self.choose(source,target,title,allowed)
        baseline=self.manager.history_edit_graph.to_data();top=2.8+.4*math.sqrt(1+.12**2)
        choices=select(self.manager.history_edit_graph,source,target,z=top)
        native=choices[1].faces()[choices[3]];source_point=native.position_at(.06,.84)
        target_point=cad.Vector(7.,2.,top+.12*7.)
        for commit in (False,True):
            self.assertTrue(self.owner.start_sketch_surface_projection(face_pair=True),self.window.statusBar().currentMessage())
            panel,session=self.owner.sketch_modifier_panel,self.manager.sketch_modifier
            self.click_world(tuple(source_point));self.assertEqual(session.source,choices[3],self.window.statusBar().currentMessage())
            self.click_world(tuple(target_point));self.assertEqual(session.face,choices[7],self.window.statusBar().currentMessage())
            self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
            link=session.preview_link;self.assertEqual(link['direction_mode'],TRACKED_CLOSED_REVOLUTION_SECTION)
            self.assertNotIn(GENERIC_TRIM_ENDPOINTS,link)
            review=panel.findChild(SketchIntersectionReview);self.assertEqual(review.rows.topLevelItemCount(),1)
            row=self.point_at_row(review,0);self.assertIn('Замкнутый сплайн',row.text(0));self.assertIn('периодический шов',row.text(0))
            self.pointer.button(True);QtTest.QTest.qWait(55);self.pointer.button(False);QtTest.QTest.qWait(110)
            self.assertIs(review.rows.currentItem(),row)
            self.assertIn('нет открытых концов',review.note.text());self.assertNotIn('Начало:',review.note.text())
            markers=session.spline_endpoint_witness.actors;self.assertEqual(len(markers),2)
            self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in markers))
            edge=session.preview_geometry[0].edges[0][1]
            self.assertTrue(edge.is_closed)
            self.assertLess((cad.Vector(*map(float,markers[1].mapper.dataset.points[0]))-edge.position_at(0.)).length,2.e-7)
            self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
            if commit:
                panel.apply_button.click();applied=self.manager.history_edit_graph
                saved,=applied.feature_step(sketch.id).parameters['links'];self.assertEqual(saved[CLOSED_REVOLUTION_ANCHOR],link[CLOSED_REVOLUTION_ANCHOR])
            else:
                reset,=[button for button in panel.findChildren(QtWidgets.QPushButton) if button.text()==self.owner.shell_language.text('Reselect Both Faces')]
                reset.click();self.assertFalse(session.spline_endpoint_witness.actors)
            panel.done_button.click();self.assertFalse(session.spline_endpoint_witness.actors)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        self.assertTrue(self.manager.redo_solid())
        path=self.directory/'Замкнутое пересечение.fcad';save_snapshot(path,applied.latest_solid,[],[],feature_graph=applied)
        reopened=load_snapshot(path,include_feature_graph=True)[-1];self.assertFalse(reopened.link_issues)
        self.assertTrue(reopened.results[sketch.id].linked_edges[0][1].is_closed)
