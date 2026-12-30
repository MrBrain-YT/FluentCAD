"""Physical face clicks create a unique closed reference with no fake anchor."""
from unittest import TestCase
import build123d as cad
from PySide6 import QtTest,QtWidgets
from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.tracked_convex_interior_section import TRACKED_CONVEX_INTERIOR_SECTION
from UI.model.tracked_closed_revolution_section import CLOSED_REVOLUTION_ANCHOR
from UI.model.snapshot import load_snapshot,save_snapshot
from test_tracked_convex_interior_section import fixture,faces
import test_native_multi_opening_trim_review as hosted


class NativeConvexInteriorSectionReviewTest(TestCase):
    setUp=hosted.NativeMultiOpeningTrimReviewTest.setUp
    cleanup_sketch=hosted.NativeMultiOpeningTrimReviewTest.cleanup_sketch
    click_world=hosted.NativeMultiOpeningTrimReviewTest.click_world
    choose=hosted.NativeMultiOpeningTrimReviewTest.choose
    point_at_row=hosted.NativeMultiOpeningTrimReviewTest.point_at_row

    def test_native_closed_interior_curve_has_no_false_periodic_anchor_and_reopens(self):
        graph,source,plate,target,datum,sketch=fixture()
        self.window.resize(1220,850);self.manager.install_parametric_graph(graph,reset_history=True)
        self.owner.edit_project_sketch(sketch)
        self.plotter.camera_position=[(1.,-2.,35.),(0.,0.,.6),(0.,1.,0.)]
        self.plotter.enable_parallel_projection();self.plotter.camera.parallel_scale=8.
        self.plotter.reset_camera_clipping_range();self.plotter.render();QtTest.QTest.qWait(120)
        self.owner.choose_sketch_link_source=lambda _kind,title,allowed=None:self.choose(source,target,title,allowed)
        baseline=self.manager.history_edit_graph.to_data();args=faces(self.manager.history_edit_graph,source,target,z=.85)
        source_point=args[1].faces()[args[3]].position_at(.86,.85);target_point=cad.Vector(5.55,0.,.85)
        for commit in (False,True):
            self.assertTrue(self.owner.start_sketch_surface_projection(face_pair=True),self.window.statusBar().currentMessage())
            panel,session=self.owner.sketch_modifier_panel,self.manager.sketch_modifier
            self.click_world(tuple(source_point));self.assertEqual(session.source,args[3],self.window.statusBar().currentMessage())
            self.click_world(tuple(target_point));self.assertEqual(session.face,args[7],self.window.statusBar().currentMessage())
            self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
            link=session.preview_link;self.assertEqual(link['direction_mode'],TRACKED_CONVEX_INTERIOR_SECTION);self.assertNotIn(CLOSED_REVOLUTION_ANCHOR,link)
            review=panel.findChild(SketchIntersectionReview);self.assertEqual(review.rows.topLevelItemCount(),1)
            row=self.point_at_row(review,0);self.assertIn('Замкнутая внутренняя кривая',row.text(0));self.assertIn('только ссылка',row.text(0))
            self.pointer.button(True);QtTest.QTest.qWait(55);self.pointer.button(False);QtTest.QTest.qWait(110)
            self.assertIs(review.rows.currentItem(),row);self.assertIn('нет физического шва',review.note.text())
            self.assertFalse(session.spline_endpoint_witness.actors)
            self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
            if commit:
                panel.apply_button.click();applied=self.manager.history_edit_graph
                saved,=applied.feature_step(sketch.id).parameters['links'];self.assertEqual(saved['direction_mode'],TRACKED_CONVEX_INTERIOR_SECTION)
            else:
                reset,=[button for button in panel.findChildren(QtWidgets.QPushButton) if button.text()==self.owner.shell_language.text('Reselect Both Faces')];reset.click()
                self.assertFalse(session.spline_endpoint_witness.actors)
            panel.done_button.click();self.assertFalse(session.spline_endpoint_witness.actors)
        self.assertTrue(self.manager.undo_solid());self.assertEqual(self.manager.history_edit_graph.to_data(),baseline)
        self.assertTrue(self.manager.redo_solid())
        path=self.directory/'Внутреннее пересечение.fcad';save_snapshot(path,applied.latest_solid,[],[],feature_graph=applied)
        reopened=load_snapshot(path,include_feature_graph=True)[-1];self.assertFalse(reopened.link_issues)
        self.assertTrue(reopened.results[sketch.id].linked_edges[0][1].is_closed)
        self.assertEqual(len(reopened.results[sketch.id].interior_reference_sections),1)
