"""Actual face picks and three independently verified seam/trim witnesses."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.tracked_physical_seam_sections import PHYSICAL_SEAM_JOINS, TRACKED_PHYSICAL_SEAM_SECTION
from UI.model.snapshot import load_snapshot, save_snapshot
import test_native_multi_opening_trim_review as hosted
from test_tracked_physical_seam_sections import setup_graph, select


class NativePhysicalSeamSectionReviewTest(TestCase):
    setUp = hosted.NativeMultiOpeningTrimReviewTest.setUp
    cleanup_sketch = hosted.NativeMultiOpeningTrimReviewTest.cleanup_sketch
    click_world = hosted.NativeMultiOpeningTrimReviewTest.click_world
    choose = hosted.NativeMultiOpeningTrimReviewTest.choose
    point_at_row = hosted.NativeMultiOpeningTrimReviewTest.point_at_row

    def test_native_revolution_and_plate_select_periodic_join_and_preserve_both_pieces(self):
        graph, source, target, sketch = setup_graph()
        self.window.resize(1220, 850)
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.owner.edit_project_sketch(sketch)
        self.plotter.camera_position = [(13., 7., 12.), (2., .1, 3.), (0., 0., 1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 7.
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(120)
        self.owner.choose_sketch_link_source = lambda _kind, title, allowed=None: self.choose(
            source, target, title, allowed)
        baseline = self.manager.history_edit_graph.to_data()
        choices = select(self.manager.history_edit_graph, source, target, z=2.8)
        native = choices[1].faces()[choices[3]]
        source_point = native.position_at(.06, .8)
        target_point = cad.Vector(5.5, 1.6, 2.8)
        for commit in (False, True):
            self.assertTrue(self.owner.start_sketch_surface_projection(face_pair=True),
                            self.window.statusBar().currentMessage())
            session, panel = self.manager.sketch_modifier, self.owner.sketch_modifier_panel
            self.click_world(tuple(source_point))
            self.assertEqual(session.source, choices[3], self.window.statusBar().currentMessage())
            self.click_world(tuple(target_point))
            self.assertEqual(session.face, choices[7], self.window.statusBar().currentMessage())
            self.assertTrue(panel.apply_button.isEnabled(), self.window.statusBar().currentMessage())
            link = session.preview_link
            self.assertEqual(link['direction_mode'], TRACKED_PHYSICAL_SEAM_SECTION)
            self.assertEqual(link['section_topology'], [{'closed': False, 'types': ['BSPLINE', 'BSPLINE']}])
            review = panel.findChild(SketchIntersectionReview)
            self.assertEqual(review.rows.topLevelItemCount(), 1)
            row = self.point_at_row(review, 0)
            self.assertIn('периодический шов', row.text(0))
            self.pointer.button(True)
            QtTest.QTest.qWait(55)
            self.pointer.button(False)
            QtTest.QTest.qWait(110)
            self.assertIs(review.rows.currentItem(), row)
            self.assertIn('Соединения на периодическом шве', review.note.text())
            self.assertIn('первая грань', review.note.text())
            markers = session.spline_endpoint_witness.actors
            self.assertEqual(len(markers), 6)
            self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in markers))
            first, second = (edge for _, edge in session.preview_geometry[0].edges)
            for actor, point in zip((markers[1], markers[3], markers[5]),
                                    (first.position_at(0.), second.position_at(1.), first.position_at(1.)), strict=True):
                self.assertLess((cad.Vector(*map(float, actor.mapper.dataset.points[0])) - point).length, 2.e-7)
            self.assertGreater(markers[4].mapper.dataset.n_points, 2)
            self.assertEqual(tuple(round(channel, 3) for channel in markers[5].GetProperty().GetColor()), (0.91, 0.82, 1.0))
            self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
            if commit:
                panel.apply_button.click()
                applied = self.manager.history_edit_graph
                saved, = applied.feature_step(sketch.id).parameters['links']
                self.assertEqual(saved[PHYSICAL_SEAM_JOINS], link[PHYSICAL_SEAM_JOINS])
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
        file = self.directory / 'Пересечение через шов.fcad'
        save_snapshot(file, applied.latest_solid, [], [], feature_graph=applied)
        reopened = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertFalse(reopened.link_issues)
        self.assertEqual(tuple(key for key, _ in reopened.results[sketch.id].linked_edges),
                         tuple(key for key, _ in applied.results[sketch.id].linked_edges))
