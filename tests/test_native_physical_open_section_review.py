"""Actual native face clicks and directed physical trim markers for generated sections."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.tracked_generic_trim_sections import GENERIC_TRIM_ENDPOINTS
from UI.model.tracked_physical_open_sections import TRACKED_PHYSICAL_OPEN_SECTION
from UI.model.snapshot import load_snapshot, save_snapshot
import test_native_multi_opening_trim_review as hosted
from test_tracked_physical_open_sections import setup_graph, select


class NativePhysicalOpenSectionReviewTest(TestCase):
    setUp = hosted.NativeMultiOpeningTrimReviewTest.setUp
    cleanup_sketch = hosted.NativeMultiOpeningTrimReviewTest.cleanup_sketch
    click_world = hosted.NativeMultiOpeningTrimReviewTest.click_world
    choose = hosted.NativeMultiOpeningTrimReviewTest.choose
    point_at_row = hosted.NativeMultiOpeningTrimReviewTest.point_at_row

    def test_native_generated_face_and_plate_review_then_cancel_apply_and_reopen(self):
        graph, source, target, sketch = setup_graph()
        self.window.resize(1220, 850)
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.owner.edit_project_sketch(sketch)
        self.plotter.camera_position = [(8., 14., 12.), (2.5, .5, 2.), (0., 0., 1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 6.4
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        self.owner.choose_sketch_link_source = lambda _kind, title, allowed=None: self.choose(
            source, target, title, allowed)
        baseline = self.manager.history_edit_graph.to_data()
        choices = select(self.manager.history_edit_graph, source, target, z=2.4)
        donor = choices[1].faces()[choices[3]]
        source_point = donor.position_at(.5, .85)
        target_point = cad.Vector(5.6, 3.2, 2.4)
        for commit in (False, True):
            self.assertTrue(self.owner.start_sketch_surface_projection(face_pair=True),
                            self.window.statusBar().currentMessage())
            panel, session = self.owner.sketch_modifier_panel, self.manager.sketch_modifier
            self.assertEqual((session.source_id, session.target_id), (source.id, target.id))
            self.click_world(tuple(source_point))
            self.assertEqual(session.source, choices[3], self.window.statusBar().currentMessage())
            self.click_world(tuple(target_point))
            self.assertEqual(session.face, choices[7], self.window.statusBar().currentMessage())
            self.assertTrue(panel.apply_button.isEnabled(), self.window.statusBar().currentMessage())
            link = session.preview_link
            self.assertEqual(link['direction_mode'], TRACKED_PHYSICAL_OPEN_SECTION)
            self.assertEqual(len(link[GENERIC_TRIM_ENDPOINTS]), 2)
            review = panel.findChild(SketchIntersectionReview)
            self.assertEqual(review.rows.topLevelItemCount(), 2)
            row = self.point_at_row(review, 1)
            self.assertIn('исходные кромки', row.text(0))
            self.pointer.button(True)
            QtTest.QTest.qWait(55)
            self.pointer.button(False)
            QtTest.QTest.qWait(110)
            self.assertIs(review.rows.currentItem(), row)
            self.assertIn('Начало:', review.note.text())
            markers = session.spline_endpoint_witness.actors
            self.assertEqual(len(markers), 4)
            self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in markers))
            selected_id, edge = session.preview_geometry[0].edges[1]
            for actor, station in zip((markers[1], markers[3]), (0., 1.), strict=True):
                self.assertLess((cad.Vector(*map(float, actor.mapper.dataset.points[0])) - edge.position_at(station)).length, 2.e-7)
            self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
            if commit:
                panel.apply_button.click()
                applied = self.manager.history_edit_graph
                saved, = applied.feature_step(sketch.id).parameters['links']
                self.assertEqual(saved[GENERIC_TRIM_ENDPOINTS], link[GENERIC_TRIM_ENDPOINTS])
            else:
                reset, = [button for button in panel.findChildren(QtWidgets.QPushButton)
                          if button.text() == self.owner.shell_language.text('Reselect Both Faces')]
                reset.click()
                self.assertFalse(session.spline_endpoint_witness.actors)
                self.assertFalse(session.preview_links)
            panel.done_button.click()
            self.assertFalse(session.spline_endpoint_witness.actors)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), applied.to_data())
        file = self.directory / 'Пространственное пересечение.fcad'
        save_snapshot(file, applied.latest_solid, [], [], feature_graph=applied)
        reopened = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertFalse(reopened.link_issues)
        self.assertEqual(reopened.results[sketch.id].linked_edges[1][0], selected_id)
