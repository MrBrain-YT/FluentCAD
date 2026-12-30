"""Physical source/target and ellipse-branch review on an inclined pierced plate."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtTest

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import pipe_input_edges
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tracked_generic_trim_sections import GENERIC_TRIM_PLATE_ELLIPSE, TRACKED_GENERIC_TRIM
import test_native_multi_opening_trim_review as native
from test_tracked_plate_ellipse_sections import FRAME, OPENINGS, ROUND_OPENINGS, design, selections


class NativePlateEllipseTrimReviewTest(TestCase):
    setUp = native.NativeMultiOpeningTrimReviewTest.setUp
    cleanup_sketch = native.NativeMultiOpeningTrimReviewTest.cleanup_sketch
    click_world = native.NativeMultiOpeningTrimReviewTest.click_world
    choose = native.NativeMultiOpeningTrimReviewTest.choose
    point_at_row = native.NativeMultiOpeningTrimReviewTest.point_at_row

    def test_native_inclined_plate_picks_exact_directed_ellipse_and_retains_pipe(self):
        self._native_ellipse_case(OPENINGS)

    def test_native_inclined_round_openings_review_same_donor_distinct_endpoints(self):
        self._native_ellipse_case(ROUND_OPENINGS, round_openings=True)

    def _native_ellipse_case(self, centers, *, round_openings=False):
        graph,cylinder,sheet,sketch,_,_=design(centers)
        graph.edit(sketch.id,parameters={'entities': [],'links': []})
        self.window.resize(1220,850)
        self.manager.install_parametric_graph(graph,reset_history=True)
        self.owner.edit_project_sketch(sketch)
        self.plotter.camera_position=[(14.,-20.,0.),(0.,0.,5.),(0.,0.,1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale=10.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        graph=self.manager.history_edit_graph
        before=graph.to_data()
        self.owner.choose_sketch_link_source=lambda _kind,title,allowed=None:self.choose(cylinder,sheet,title,allowed)
        source_pick,target_pick=selections(graph,cylinder,sheet)[3::4]
        self.assertTrue(self.owner.start_sketch_surface_projection(face_pair=True),self.window.statusBar().currentMessage())
        session=self.manager.sketch_modifier
        panel=self.owner.sketch_modifier_panel
        self.assertFalse(panel.apply_button.isEnabled())
        self.click_world((1.2,-1.6,2.4))
        self.assertEqual(session.source,source_pick,self.window.statusBar().currentMessage())
        self.assertFalse(panel.apply_button.isEnabled())
        self.click_world(tuple(FRAME.from_local_coords((3.4,3.,0.))))
        self.assertEqual(session.face,target_pick,self.window.statusBar().currentMessage())
        self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
        link=session.preview_link
        self.assertEqual(link['direction_mode'],TRACKED_GENERIC_TRIM)
        self.assertIs(link[GENERIC_TRIM_PLATE_ELLIPSE],True)
        review=panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(),3)
        row=self.point_at_row(review,1)
        self.assertIn('Эллиптическая дуга 2',row.text(0))
        self.pointer.button(True)
        QtTest.QTest.qWait(60)
        self.pointer.button(False)
        QtTest.QTest.qWait(120)
        self.assertIs(review.rows.currentItem(),row)
        name,arc=session.preview_geometry[0].edges[1]
        self.assertEqual(arc.geom_type,cad.GeomType.ELLIPSE)
        for marker,t in zip(session.spline_endpoint_witness.actors[1::2],(0.,1.),strict=True):
            self.assertFalse(marker.GetPickable())
            self.assertLess((cad.Vector(marker.mapper.dataset.points[0])-arc.position_at(t)).length,2.e-7)
        if round_openings:
            from UI.model.tracked_generic_trim_sections import GENERIC_ROUND_OPENING_WITNESSES, tracked_round_opening_descriptions

            seen=[]
            for branch,terminal in link[GENERIC_ROUND_OPENING_WITNESSES][0]:
                current=self.point_at_row(review,branch)
                self.pointer.button(True)
                QtTest.QTest.qWait(60)
                self.pointer.button(False)
                QtTest.QTest.qWait(120)
                self.assertIs(review.rows.currentItem(),current)
                number,kind=tracked_round_opening_descriptions(link,branch+1)[terminal]
                caption=('Исходное круглое отверстие' if kind=='CIRCLE' else 'Исходное эллиптическое отверстие')
                self.assertIn(f'{caption} {number}',review.note.text())
                donor,mark=session.spline_endpoint_witness.actors[2*terminal:2*terminal+2]
                seen.append((tuple(map(tuple,donor.mapper.dataset.points)),cad.Vector(mark.mapper.dataset.points[0])))
            self.assertEqual(seen[0][0],seen[1][0])
            self.assertGreater((seen[0][1]-seen[1][1]).length,.2)
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        applied=self.manager.history_edit_graph
        self.assertIs(applied.feature_step(sketch.id).parameters['links'][0][GENERIC_TRIM_PLATE_ELLIPSE],True)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(session.spline_endpoint_witness.actors)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),applied.to_data())
        path=self.directory/'Наклонное пересечение.fcad'
        save_snapshot(path,applied.latest_solid,[],[],feature_graph=applied)
        reopened=load_snapshot(path,include_feature_graph=True)[-1]
        self.assertFalse(lost_projections(reopened,sketch.id))
        pipe=Feature.create('Трубка по эллиптической дуге','pipe',{'path':[[sketch.id,'derived:'+name]],'size':.12},sketch.id)
        built=reopened.inserting(len(reopened.features),[pipe])
        self.assertTrue(built.results[pipe.id].is_valid)
        result,=pipe_input_edges(pipe.parameters,built.results,built.body_names)
        for t in (0.,.19,.67,1.):
            self.assertLess((result.position_at(t)-arc.position_at(t)).length,2.e-7)
