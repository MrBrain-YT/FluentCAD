"""Use native viewport picks and inspect physical row-scoped spline endpoint traces."""
from unittest import TestCase

import build123d as cad
from OCP.BRep import BRep_Tool
from PySide6 import QtCore,QtTest,QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.spline_section_endpoint_owners import SPLINE_SECTION_ENDPOINT_OWNERS
import test_native_spherical_patch_pair_pick as native
from test_exact_spline_bounded_opening_links import arguments,fixture


class NativeBoundedSplineEndpointReviewTest(TestCase):
    setUp=native.NativeSphericalPatchPairPickTest.setUp
    cleanup_sketch=native.NativeSphericalPatchPairPickTest.cleanup_sketch
    click_world=native.NativeSphericalPatchPairPickTest.click_world

    def choose(self,identity,allowed):
        self.assertIn(identity,allowed)
        return identity

    def hit(self,solid,index,uv):
        support=solid.faces()[index]
        native_surface=BRep_Tool.Surface_s(support.wrapped)
        self.click_world(native_surface.Value(*uv).Coord())

    def click_row(self,review,index):
        rows=review.rows
        row=rows.topLevelItem(index)
        rows.scrollToItem(row)
        QtTest.QTest.qWait(30)
        QtTest.QTest.mouseClick(rows.viewport(),QtCore.Qt.LeftButton,
                                pos=rows.visualItemRect(row).center())
        self.assertIs(rows.currentItem(),row)
        return row

    def test_native_spline_pair_highlights_start_and_end_only_for_selected_row(self):
        graph,_,_,first,second,receiver=fixture()
        self.manager.install_parametric_graph(graph,reset_history=True)
        self.owner.edit_project_sketch(receiver)
        self.plotter.camera_position=[(4.,3.,24.),(4.,3.,0.),(0.,1.,0.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale=6.5
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        graph=self.manager.history_edit_graph
        before=graph.to_data()
        self.owner.choose_sketch_link_source=lambda _kind,title,allowed=None:self.choose(
            second.id if title in ('Выберите второе тело','Выберите второе твёрдое тело') else first.id,allowed)
        self.assertTrue(self.owner.start_sketch_surface_projection(face_pair=True),
                        self.window.statusBar().currentMessage())
        session=self.manager.sketch_modifier
        panel=self.owner.sketch_modifier_panel
        exact=panel.findChild(QtWidgets.QCheckBox,'sketchFacePairExactSplineSpline')
        self.assertIsNotNone(exact)
        self.assertFalse(exact.isChecked())
        QtTest.QTest.mouseClick(exact,QtCore.Qt.LeftButton)
        self.assertTrue(exact.isChecked())
        self.assertEqual((session.source_id,session.target_id),(first.id,second.id))
        _,original,_,source_index,_,other,_,target_index=arguments(graph,first,second)
        self.hit(original,source_index,(.70,.29))
        self.assertEqual(session.source,source_index,self.window.statusBar().currentMessage())
        self.assertFalse(panel.apply_button.isEnabled())
        self.hit(other,target_index,(.65,.24))
        self.assertEqual(session.face,target_index,self.window.statusBar().currentMessage())
        self.assertTrue(panel.apply_button.isEnabled(),self.window.statusBar().currentMessage())
        link=session.preview_link
        self.assertEqual(len(link[SPLINE_SECTION_ENDPOINT_OWNERS]),3)
        review=panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(),3)
        camera=self.plotter.camera_position
        old_actors=()
        for index in (0,1,2):
            row=self.click_row(review,index)
            self.assertEqual(session.highlighted_section,session.review_rows[index].key)
            self.assertIn('проверенные концы',row.text(0))
            self.assertIn('Начало:',review.note.text())
            self.assertIn('Конец:',review.note.text())
            self.assertIn('Грань 1',review.note.text())
            self.assertIn('Янтарным',row.toolTip(0))
            overlay=session.spline_endpoint_witness
            self.assertEqual(len(overlay.actors),4)
            self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in overlay.actors))
            self.assertTrue(all(actor is not old for actor in overlay.actors for old in old_actors))
            old_actors=overlay.actors
            selected=session.preview_geometry[0].edges[index][1]
            for actor,t in zip((overlay.actors[1],overlay.actors[3]),(0.,1.),strict=True):
                marker=cad.Vector(actor.mapper.dataset.points[0])
                self.assertLess((marker-selected.position_at(t)).length,2.e-7)
            self.assertEqual(self.plotter.camera_position,camera)
            self.assertEqual(self.manager.history_edit_graph.to_data(),before)

        QtTest.QTest.mouseClick(review.clear,QtCore.Qt.LeftButton)
        self.assertFalse(session.spline_endpoint_witness.actors)
        self.assertIsNone(session.highlighted_section)
        self.assertTrue(panel.apply_button.isEnabled())
        QtTest.QTest.mouseClick(panel.apply_button,QtCore.Qt.LeftButton)
        history=self.manager.history_edit_graph
        saved,=history.feature_step(receiver.id).parameters['links']
        self.assertEqual(saved[SPLINE_SECTION_ENDPOINT_OWNERS],link[SPLINE_SECTION_ENDPOINT_OWNERS])
        self.assertEqual(len(history.results[receiver.id].linked_edges),3)
        QtTest.QTest.mouseClick(panel.done_button,QtCore.Qt.LeftButton)
        self.assertFalse(session.spline_endpoint_witness.actors)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(),before)
