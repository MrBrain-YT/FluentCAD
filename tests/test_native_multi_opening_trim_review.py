"""Actual X11 face picks and branch review on a cylinder and three-window plate."""
from unittest import TestCase

import build123d as cad
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from UI.main.sketch_intersection_review import SketchIntersectionReview
from UI.model.feature_graph import Feature
from UI.model.sketch_lost_projections import lost_projections
from UI.model.sketch_pipe import pipe_input_edges
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.model.tracked_generic_trim_sections import GENERIC_TRIM_ENDPOINTS, TRACKED_GENERIC_TRIM
import test_native_spherical_patch_pair_pick as viewport_fixture
from test_planar_elliptic_point_viewport import viewport_position
from test_tracked_multi_opening_trim_sections import THREE_OPENINGS, dense_openings, design, selectors


class NativeMultiOpeningTrimReviewTest(TestCase):
    setUp = viewport_fixture.NativeSphericalPatchPairPickTest.setUp
    cleanup_sketch = viewport_fixture.NativeSphericalPatchPairPickTest.cleanup_sketch
    click_world = viewport_fixture.NativeSphericalPatchPairPickTest.click_world

    def choose(self, first, second, title, allowed):
        wanted = second.id if title in ('Выберите второе тело', 'Выберите второе твёрдое тело') else first.id
        self.assertIn(wanted, allowed)
        return wanted

    def point_at_row(self, review, index):
        tree = review.rows
        row = tree.topLevelItem(index)
        tree.scrollToItem(row)
        QtTest.QTest.qWait(30)
        viewport = tree.viewport()
        local = tree.visualItemRect(row).center()
        self.assertTrue(viewport.rect().contains(local))
        desktop = viewport.mapToGlobal(local)
        self.assertIs(self.app.widgetAt(desktop), viewport)
        QtGui.QCursor.setPos(desktop)
        QtTest.QTest.qWait(110)
        return row

    def hover_world(self, world):
        projected = viewport_position(self.plotter, world)
        self.assertIsNotNone(projected)
        pixel = QtCore.QPoint(*projected)
        self.assertTrue(self.plotter.rect().contains(pixel))
        desktop = self.plotter.mapToGlobal(pixel)
        self.assertIs(self.app.widgetAt(desktop), self.plotter)
        QtGui.QCursor.setPos(desktop)
        deadline = QtCore.QDeadlineTimer(4500)
        session = self.manager.sketch_modifier
        while not session.preview_links and not deadline.hasExpired():
            QtTest.QTest.qWait(20)

    def test_select_fifth_branch_show_only_its_ends_cancel_and_apply_once(self):
        self._native_trim_case(THREE_OPENINGS, 5)

    def test_select_sixteenth_branch_in_scrollable_review_and_save(self):
        self._native_trim_case(dense_openings(14), 16)

    def test_round_openings_review_uses_original_closed_conic_donor(self):
        from test_tracked_round_plate_openings import OPENINGS, design as round_design

        def fixture(holes):
            graph, cylinder, sheet, sketch, link, geometry = round_design(holes)
            return graph, cylinder, sheet, sketch, None, link, geometry

        self._native_trim_case(OPENINGS, 5, fixture=fixture, round_openings=True)

    def _native_trim_case(self, holes, count, *, fixture=design, round_openings=False):
        graph, cylinder, sheet, sketch, _, _, _ = fixture(holes)
        graph.edit(sketch.id, parameters={'entities': [], 'links': []})
        self.window.resize(1220, 850)
        self.manager.install_parametric_graph(graph, reset_history=True)
        self.owner.edit_project_sketch(sketch)
        self.plotter.camera_position = [(6., -28., 12.), (0., 0., 5.), (0., 0., 1.)]
        self.plotter.enable_parallel_projection()
        self.plotter.camera.parallel_scale = 8.5
        self.plotter.reset_camera_clipping_range()
        self.plotter.render()
        QtTest.QTest.qWait(125)
        self.owner.choose_sketch_link_source = lambda _kind, title, allowed=None: self.choose(
            cylinder, sheet, title, allowed)
        baseline = self.manager.history_edit_graph.to_data()
        self.assertFalse(self.manager.history_edit_graph.feature_step(sketch.id).parameters.get('links'))
        picks = selectors(self.manager.history_edit_graph, cylinder, sheet)

        for commit in (False, True):
            self.assertTrue(self.owner.start_sketch_surface_projection(face_pair=True),
                            self.window.statusBar().currentMessage())
            panel, session = self.owner.sketch_modifier_panel, self.manager.sketch_modifier
            self.assertEqual((session.source_id, session.target_id), (cylinder.id, sheet.id))
            self.assertIsNone(session.source)
            self.assertIsNone(session.face)
            self.assertFalse(panel.apply_button.isEnabled())
            self.click_world((0., -2., 4.4))
            self.assertEqual(session.source, picks[3], self.window.statusBar().currentMessage())
            self.assertIsNone(session.face)
            self.assertFalse(panel.apply_button.isEnabled())
            self.hover_world((3.2, 0., 7.5))
            self.assertIsNone(session.face)
            hovering, = session.preview_geometry
            self.assertEqual(len(hovering.edges), count)
            self.assertFalse(session.review_rows)
            self.assertFalse(panel.apply_button.isEnabled())
            self.assertFalse(session.confirm())
            self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
            self.click_world((3.2, 0., 7.5))
            self.assertEqual(session.face, picks[7], self.window.statusBar().currentMessage())
            self.assertTrue(panel.apply_button.isEnabled(), self.window.statusBar().currentMessage())
            link = session.preview_link
            self.assertEqual(link['direction_mode'], TRACKED_GENERIC_TRIM)
            self.assertEqual(len(link[GENERIC_TRIM_ENDPOINTS]), count)
            if round_openings:
                from UI.model.tracked_generic_trim_sections import GENERIC_ROUND_OPENING_WITNESSES
                self.assertEqual(len(link[GENERIC_ROUND_OPENING_WITNESSES]), len(holes))
            review = panel.findChild(SketchIntersectionReview)
            self.assertEqual(review.rows.topLevelItemCount(), count)
            self.point_at_row(review, 0)
            first, = session.section_actors[session.review_rows[0].key]
            self.assertAlmostEqual(first.GetProperty().GetOpacity(), .72)
            self.assertFalse(session.spline_endpoint_witness.actors)
            last = self.point_at_row(review, count - 1)
            self.assertIn('исходные кромки', last.text(0))
            self.pointer.button(True)
            QtTest.QTest.qWait(60)
            self.pointer.button(False)
            QtTest.QTest.qWait(120)
            self.assertIs(review.rows.currentItem(), last)
            self.assertEqual(session.highlighted_section, session.review_rows[count - 1].key)
            self.assertAlmostEqual(first.GetProperty().GetOpacity(), .24)
            witnesses = session.spline_endpoint_witness.actors
            self.assertEqual(len(witnesses), 4)
            self.assertTrue(all(not actor.GetPickable() and not actor.GetUseBounds() for actor in witnesses))
            if round_openings:
                self.assertTrue(any(actor.mapper.dataset.n_points > 2 for actor in (witnesses[0], witnesses[2])))

            self.assertIn('Начало:', review.note.text())
            self.assertIn('конец:', review.note.text().casefold())
            named, visible = session.preview_geometry[0].edges[count - 1]
            self.assertEqual(named, f"{link['id']}:section:{count}:1")
            for actor, station in zip((witnesses[1], witnesses[3]), (0., 1.), strict=True):
                self.assertLess((cad.Vector(actor.mapper.dataset.points[0]) - visible.position_at(station)).length, 2.e-7)
            if round_openings:
                from UI.model.tracked_generic_trim_sections import GENERIC_ROUND_OPENING_WITNESSES, tracked_round_opening_descriptions

                pair = link[GENERIC_ROUND_OPENING_WITNESSES][0]
                seen = []
                for branch, terminal in pair:
                    row = self.point_at_row(review, branch)
                    self.pointer.button(True)
                    QtTest.QTest.qWait(60)
                    self.pointer.button(False)
                    QtTest.QTest.qWait(120)
                    self.assertIs(review.rows.currentItem(), row)
                    number, kind = tracked_round_opening_descriptions(link, branch+1)[terminal]
                    caption = ('Исходное круглое отверстие' if kind == 'CIRCLE' else 'Исходное эллиптическое отверстие')
                    self.assertIn(f'{caption} {number}', review.note.text())
                    actors = session.spline_endpoint_witness.actors
                    self.assertEqual(len(actors), 4)
                    edge_actor, marker_actor = actors[2*terminal:2*terminal+2]
                    seen.append((tuple(map(tuple,edge_actor.mapper.dataset.points)),
                                 cad.Vector(marker_actor.mapper.dataset.points[0])))
                self.assertEqual(seen[0][0], seen[1][0])
                self.assertGreater((seen[0][1] - seen[1][1]).length, .2)
            self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
            if commit:
                QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
                applied = self.manager.history_edit_graph
                saved, = applied.feature_step(sketch.id).parameters['links']
                self.assertEqual(saved[GENERIC_TRIM_ENDPOINTS], link[GENERIC_TRIM_ENDPOINTS])
                self.assertEqual(applied.results[sketch.id].linked_edges[count - 1][0], named)
                self.assertFalse(panel.apply_button.isEnabled())
            else:
                label = self.owner.shell_language.text('Reselect Both Faces')
                reset, = [button for button in panel.findChildren(QtWidgets.QPushButton) if button.text() == label]
                QtTest.QTest.mouseClick(reset, QtCore.Qt.LeftButton)
                self.assertIsNone(session.source)
                self.assertIsNone(session.face)
                self.assertFalse(session.preview_links)
                self.assertFalse(panel.apply_button.isEnabled())
                self.assertFalse(session.spline_endpoint_witness.actors)
            QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
            self.assertFalse(session.preview)
            self.assertFalse(session.spline_endpoint_witness.actors)
            if not commit:
                self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)

        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), baseline)
        self.assertTrue(self.manager.redo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), applied.to_data())
        file = self.directory / f'Пересечение {count} ветвей.fcad'
        save_snapshot(file, applied.latest_solid, [], [], feature_graph=applied)
        reopened = load_snapshot(file, include_feature_graph=True)[-1]
        self.assertFalse(lost_projections(reopened, sketch.id))
        self.assertEqual(reopened.results[sketch.id].linked_edges[count - 1][0], named)
        pipe = Feature.create('Труба по выбранной ветви', 'pipe', {'path': [[sketch.id, 'derived:' + named]],
                                                             'size': .2}, sketch.id)
        with_pipe = reopened.inserting(len(reopened.features), [pipe])
        path, = pipe_input_edges(pipe.parameters, with_pipe.results, with_pipe.body_names)
        self.assertTrue(with_pipe.results[pipe.id].is_valid)
        for t in (0., .4, 1.):
            self.assertLess((path.position_at(t) - visible.position_at(t)).length, 2.e-7)
