"""Actual native 3D selection of the opt-in exact revolution circle."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.exact_revolution_plane_section import EXACT_REVOLUTION_PLANE_SECTION
from UI.model.tracked_generic_trim_sections import GENERIC_TRIM_ENDPOINTS
from UI.model.tracked_physical_seam_sections import TRACKED_PHYSICAL_SEAM_SECTION
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.legacy_conversion import encode_body
import test_native_multi_opening_trim_review as hosted
from test_tracked_physical_seam_sections import setup_graph, select
from test_exact_revolution_plane_section import expected_radius


class NativeExactRevolutionSectionReviewTest(TestCase):
    setUp = hosted.NativeMultiOpeningTrimReviewTest.setUp
    cleanup_sketch = hosted.NativeMultiOpeningTrimReviewTest.cleanup_sketch
    click_world = hosted.NativeMultiOpeningTrimReviewTest.click_world
    choose = hosted.NativeMultiOpeningTrimReviewTest.choose
    point_at_row = hosted.NativeMultiOpeningTrimReviewTest.point_at_row

    def _fixture(self, *, full=False):
        graph, source, target, sketch = setup_graph()
        if full:
            plate = cad.Solid.make_box(12., 12., .4, cad.Plane(origin=(-6., -6., 2.4)))
            graph.edit(target.id, parameters={'brep':encode_body(plate)})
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
        choices = select(self.manager.history_edit_graph, source, target, z=2.8)
        native = choices[1].faces()[choices[3]]
        return source, target, sketch, choices, native.position_at(.06, .8), cad.Vector(5.5, 1.6, 2.8)

    def test_native_arc_opt_in_toggle_review_cancel_apply_and_reopen(self):
        source, target, sketch, choices, source_point, target_point = self._fixture()
        baseline = self.manager.history_edit_graph.to_data()
        for commit in (False, True):
            self.assertTrue(self.owner.start_sketch_surface_projection(face_pair=True),
                            self.window.statusBar().currentMessage())
            session, panel = self.manager.sketch_modifier, self.owner.sketch_modifier_panel
            exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactRevolutionPlane')
            self.assertIsNotNone(exact)
            self.assertEqual(exact.text(), 'Точное круговое сечение поверхности вращения')
            self.assertFalse(exact.isChecked())
            self.click_world(tuple(source_point))
            self.assertEqual(session.source, choices[3], self.window.statusBar().currentMessage())
            self.click_world(tuple(target_point))
            self.assertEqual(session.face, choices[7], self.window.statusBar().currentMessage())
            self.assertEqual(session.preview_link['direction_mode'], TRACKED_PHYSICAL_SEAM_SECTION)
            exact.click()
            self.assertTrue(panel.apply_button.isEnabled(), self.window.statusBar().currentMessage())
            self.assertEqual(session.preview_link['direction_mode'], EXACT_REVOLUTION_PLANE_SECTION)
            link = session.preview_link
            self.assertEqual(link['section_topology'], [{'closed':False,'types':['CIRCLE']}])
            self.assertEqual(len(session.preview_geometry[0].edges), 1)
            key, arc = session.preview_geometry[0].edges[0]
            self.assertAlmostEqual(arc.radius, expected_radius(2.8), places=7)
            review = panel.findChild(SketchIntersectionReview)
            self.assertEqual(review.rows.topLevelItemCount(), 1)
            row = self.point_at_row(review, 0)
            self.assertIn('Точная круговая дуга', row.text(0))
            self.pointer.button(True)
            QtTest.QTest.qWait(55)
            self.pointer.button(False)
            QtTest.QTest.qWait(110)
            self.assertIs(review.rows.currentItem(), row)
            self.assertIn('Начало: вторая грань; конец: вторая грань', review.note.text())
            markers = session.spline_endpoint_witness.actors
            self.assertEqual(len(markers), 4)
            self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in markers))
            for actor, point in zip((markers[1], markers[3]), (arc.position_at(0.), arc.position_at(1.)), strict=True):
                self.assertLess((cad.Vector(*map(float, actor.mapper.dataset.points[0])) - point).length, 2.e-7)
            self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
            if commit:
                panel.apply_button.click()
                applied = self.manager.history_edit_graph
                saved, = applied.feature_step(sketch.id).parameters['links']
                self.assertEqual(saved['direction_mode'], EXACT_REVOLUTION_PLANE_SECTION)
                self.assertEqual(saved[GENERIC_TRIM_ENDPOINTS], link[GENERIC_TRIM_ENDPOINTS])
            else:
                exact.click()
                self.assertEqual(session.preview_link['direction_mode'], TRACKED_PHYSICAL_SEAM_SECTION)
                self.assertFalse(session.spline_endpoint_witness.actors)
                reset, = [button for button in panel.findChildren(QtWidgets.QPushButton)
                          if button.text() == self.owner.shell_language.text('Reselect Both Faces')]
                reset.click()
                self.assertFalse(session.preview_links)
            panel.done_button.click()
            self.assertFalse(session.spline_endpoint_witness.actors)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        self.assertTrue(self.manager.redo_solid())
        file = self.directory / 'Точное круговое сечение вращения.fcad'
        save_snapshot(file, applied.latest_solid, [], [], feature_graph=applied)
        reopened = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertFalse(reopened.link_issues)
        reopened_key, reopened_arc = reopened.results[sketch.id].linked_edges[0]
        self.assertEqual(reopened_key, key)
        self.assertEqual(reopened_arc.geom_type, cad.GeomType.CIRCLE)
        self.assertAlmostEqual(reopened_arc.radius, arc.radius, places=7)

    def test_native_full_circle_has_no_fabricated_endpoint_markers(self):
        _, _, sketch, choices, source_point, target_point = self._fixture(full=True)
        before = self.manager.history_edit_graph.to_data()
        self.assertTrue(self.owner.start_sketch_surface_projection(face_pair=True),
                        self.window.statusBar().currentMessage())
        session, panel = self.manager.sketch_modifier, self.owner.sketch_modifier_panel
        exact = panel.findChild(QtWidgets.QCheckBox, 'sketchFacePairExactRevolutionPlane')
        exact.click()
        self.click_world(tuple(source_point))
        self.assertEqual(session.source, choices[3], self.window.statusBar().currentMessage())
        self.click_world(tuple(target_point))
        self.assertEqual(session.face, choices[7], self.window.statusBar().currentMessage())
        self.assertTrue(panel.apply_button.isEnabled(), self.window.statusBar().currentMessage())
        link = session.preview_link
        self.assertEqual(link['direction_mode'], EXACT_REVOLUTION_PLANE_SECTION)
        self.assertEqual(link['section_topology'], [{'closed':True,'types':['CIRCLE']}])
        self.assertNotIn(GENERIC_TRIM_ENDPOINTS, link)
        review = panel.findChild(SketchIntersectionReview)
        self.assertEqual(review.rows.topLevelItemCount(), 1)
        row = self.point_at_row(review, 0)
        self.assertIn('Точная окружность сечения поверхности вращения', row.text(0))
        self.pointer.button(True)
        QtTest.QTest.qWait(55)
        self.pointer.button(False)
        QtTest.QTest.qWait(110)
        self.assertIs(review.rows.currentItem(), row)
        self.assertFalse(session.spline_endpoint_witness.actors)
        _, circle = session.preview_geometry[0].edges[0]
        self.assertTrue(circle.is_closed)
        self.assertAlmostEqual(circle.radius, expected_radius(2.8), places=7)
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        panel.apply_button.click()
        panel.done_button.click()
        self.assertTrue(self.manager.history_edit_graph.results[sketch.id].linked_edges[0][1].is_closed)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
