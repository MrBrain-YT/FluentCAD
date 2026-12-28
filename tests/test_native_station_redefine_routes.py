"""Exercise the real model browser, preview actors and single history commit on X11."""
from unittest import TestCase

from PySide6 import QtCore, QtTest

import test_native_sketch_dimension_edit as native_fixture
import test_sketch_redefine_station_across_datums as crossed_fixture
import test_sketch_redefine_station_patch_across_datums as patch_fixture
import test_sketch_redefine_tracked_two_sketch_pair as tracked_fixture


class NativeStationRedefineRoutesTest(TestCase):
    def setUp(self):
        native = native_fixture.NativeSketchDimensionTest()
        self.addCleanup(native.doCleanups)
        native.setUp()
        native.finish_test()
        self.view, self.manager = native.view, native.manager

    def run_browser_review(self, receiver, review):
        browser = self.view.model_browser
        self.assertIn(('sketch', receiver.id), browser.object_rows)
        menu = browser._object_menu(browser.object_rows[('sketch', receiver.id)])
        self.addCleanup(menu.deleteLater)
        action, = [entry for entry in menu.actions() if entry.text() == 'Переопределить плоскость эскиза…']
        self.assertTrue(action.isEnabled())
        errors, previews = [], []

        def ready():
            dialog = self.view.panel_inputs.active_dialog
            try:
                self.assertIsNotNone(dialog)
                self.assertFalse(dialog.isWindow())
                review(dialog, previews)
            except Exception as error:
                errors.append(error)
                if dialog is not None:
                    dialog.reject()

        QtCore.QTimer.singleShot(0, ready)
        action.trigger()
        if errors:
            raise errors[0]
        self.assertEqual(len(previews), 1)
        preview, actors = previews[0]
        self.assertIsNone(preview.pending)
        self.assertFalse(preview.actors)
        self.assertTrue(actors)
        self.assertIsNone(self.view.panel_inputs.active_dialog)

    def assert_preview(self, dialog, graph, receiver, previews):
        self.assertTrue(dialog.confirm.isEnabled(), dialog.review_label.text())
        self.assertIn('Связанные пространственные кривые останутся', dialog.review_label.text())
        preview = dialog.preview.__self__
        self.assertIsNotNone(preview.pending)
        self.assertTrue(preview.actors)
        self.assertTrue(all(not actor.GetPickable() for actor in preview.actors))
        previews.append((preview, tuple(preview.actors)))
        self.assertEqual(self.manager.parametric_graph.to_data(), graph.to_data())
        tracked_fixture.RedefineTrackedTwoSketchPairTest.assert_stationary(
            self, graph.results[receiver.id], dialog.plan.graph.results[receiver.id])

    def assert_single_undo_redo(self, graph, receiver, expected):
        manager = self.manager
        self.assertEqual(len(manager.graph_undo), 1)
        applied = manager.parametric_graph
        self.assertEqual(applied.feature_step(receiver.id).input_id, expected(applied))
        tracked_fixture.RedefineTrackedTwoSketchPairTest.assert_stationary(
            self, graph.results[receiver.id], applied.results[receiver.id])
        applied_data = applied.to_data()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), applied_data)

    def test_later_patch_cancel_hidden_or_grouped_review_and_single_undo_redo(self):
        graph, _, _, receiver, _, _ = tracked_fixture.receive()
        graph, _, _, patch, offset, first, second = patch_fixture.later_patch_across_datums(graph, receiver)
        manager, view = self.manager, self.view
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        before = graph.to_data()
        initial_groups = list(view.timeline_groups)
        self.addCleanup(setattr, view, 'timeline_groups', initial_groups)
        for mode in ('cancel', 'hidden', 'grouped', 'apply'):
            with self.subTest(mode=mode):
                def review(dialog, previews):
                    self.assertTrue(dialog.use_later_surface.isVisible())
                    QtTest.QTest.mouseClick(dialog.use_later_surface, QtCore.Qt.LeftButton)
                    selected = dialog.plane.findData(f'surface:{patch.id}')
                    self.assertGreaterEqual(selected, 0)
                    self.assertEqual(dialog.plane.findData(f'surface:{offset.id}'), -1)
                    dialog.plane.setCurrentIndex(selected)
                    self.assert_preview(dialog, graph, receiver, previews)
                    self.assertEqual(dialog.plan.advanced_surface.affected_ids, (receiver.id, first.id, second.id, patch.id))
                    if mode == 'grouped':
                        view.timeline_groups = [*initial_groups, {
                            'name': 'Crossed group added during review', 'features': [second.id], 'collapsed': False,
                        }]
                    if mode == 'hidden':
                        self.assertTrue(view.set_surface_body_visibility(patch.id, False))
                    if mode == 'cancel':
                        dialog.reject()
                    else:
                        QtTest.QTest.mouseClick(dialog.confirm, QtCore.Qt.LeftButton)
                self.run_browser_review(receiver, review)
                if mode != 'apply':
                    self.assertEqual(manager.parametric_graph.to_data(), before)
                    self.assertFalse(manager.graph_undo)
                if mode == 'hidden':
                    self.assertTrue(view.set_surface_body_visibility(patch.id, True))
                if mode == 'grouped':
                    view.timeline_groups = initial_groups

        def parent_pinned_to_patch(applied):
            datum = applied.feature_step(applied.feature_step(receiver.id).input_id)
            self.assertEqual(datum.input_id, patch.id)
            self.assertTrue(applied.feature_precedes(receiver.id, first.id))
            self.assertTrue(applied.feature_precedes(first.id, second.id))
            for plane in (first, second):
                self.assertEqual(crossed_fixture.frame(applied, plane), crossed_fixture.frame(graph, plane))
            return datum.id

        self.assert_single_undo_redo(graph, receiver, parent_pinned_to_patch)

    def test_later_datum_review_blocks_a_new_crossed_group_then_commits_once(self):
        graph, _, _, receiver, _, _ = tracked_fixture.receive()
        graph, first, second, target = crossed_fixture.independent_planes(graph, tilted=True)
        manager, view = self.manager, self.view
        manager.install_parametric_graph(graph, allow_empty=True, reset_history=True)
        before = graph.to_data()
        initial_groups = list(view.timeline_groups)
        self.addCleanup(setattr, view, 'timeline_groups', initial_groups)
        for blocked in (True, False):
            def review(dialog, previews):
                self.assertTrue(dialog.use_later.isVisible())
                QtTest.QTest.mouseClick(dialog.use_later, QtCore.Qt.LeftButton)
                self.assertEqual(dialog.plane.findData(target.id), -1)
                QtTest.QTest.mouseClick(dialog.allow_reorient, QtCore.Qt.LeftButton)
                index = dialog.plane.findData(target.id)
                self.assertGreaterEqual(index, 0)
                self.assertGreaterEqual(dialog.plane.findData(first.id), 0)
                self.assertGreaterEqual(dialog.plane.findData(second.id), 0)
                dialog.plane.setCurrentIndex(index)
                self.assert_preview(dialog, graph, receiver, previews)
                self.assertEqual(dialog.plan.advanced_datum.affected_ids, (receiver.id, first.id, second.id, target.id))
                if blocked:
                    view.timeline_groups = [*initial_groups, {
                        'name': 'Group after opening the review', 'features': [first.id], 'collapsed': False,
                    }]
                QtTest.QTest.mouseClick(dialog.confirm, QtCore.Qt.LeftButton)
            self.run_browser_review(receiver, review)
            if blocked:
                self.assertEqual(manager.parametric_graph.to_data(), before)
                self.assertFalse(manager.graph_undo)
                view.timeline_groups = initial_groups

        def assert_history_order(applied):
            self.assertTrue(applied.feature_precedes(target.id, receiver.id))
            self.assertTrue(applied.feature_precedes(receiver.id, first.id))
            self.assertTrue(applied.feature_precedes(first.id, second.id))
            for plane in (first, second):
                self.assertEqual(crossed_fixture.frame(applied, plane), crossed_fixture.frame(graph, plane))
            return target.id

        self.assert_single_undo_redo(graph, receiver, assert_history_order)
