"""A failed pair names its source and target without applying the good subset."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtWidgets

from UI.main.sketch_projection_pair_review import SketchProjectionPairReview
from UI.model.sketch_projection_batch import ProjectionPairCache, review_projection_pairs

import test_projection_target_features as target_fixture


class ProjectionMatrixTest(TestCase):
    def test_all_pairs_are_reviewed_even_when_the_first_native_pair_fails(self):
        called = []

        def build(curve, choice):
            called.append((curve, choice))
            if (curve, choice) in [('a', ('upper', 0)), ('b', ('lower', 0))]:
                raise ValueError(curve + ' is outside ' + choice[0])
            return {'curve': curve, 'target': choice[0]}, SimpleNamespace(edges=(object(),))

        faces = (('upper', 0), ('lower', 0))
        pairs, findings = review_projection_pairs(('a', 'b'), faces, build, tuple, limit=48)
        self.assertEqual(called, [('a', faces[0]), ('a', faces[1]), ('b', faces[0]), ('b', faces[1])])
        self.assertEqual(pairs, ())
        self.assertEqual([(row.source_number, row.target_id, row.face_number, row.usable) for row in findings],
                         [(1, 'upper', 1, False), (1, 'lower', 1, True),
                          (2, 'upper', 1, True), (2, 'lower', 1, False)])
        self.assertEqual([row.reason for row in findings if not row.usable],
                         ['a is outside upper', 'b is outside lower'])

    def test_budget_exits_before_geometry_and_empty_native_result_is_rejected(self):
        def forbidden(*_):
            self.fail('The pair limit must run before the geometry calculation.')

        with self.assertRaisesRegex(ValueError, 'at most 48'):
            review_projection_pairs(range(7), [('part', i) for i in range(7)], forbidden, tuple, limit=48)
        pairs, rows = review_projection_pairs(('a',), (('part', 3),),
                                              lambda *_: ({}, SimpleNamespace(edges=())), tuple, limit=48)
        self.assertEqual(pairs, ())
        self.assertEqual(rows[0].face_number, 4)
        self.assertFalse(rows[0].usable)
        self.assertIn('no projected edges', rows[0].reason)


    def test_native_pair_cache_retains_errors_until_the_exact_support_or_direction_changes(self):
        cache = ProjectionPairCache(2)
        source, support, edited = object(), object(), object()
        key = ('name', 'feature', 0)
        cache.begin(('vector', 1))
        rejected = Mock(side_effect=ValueError('outside trimmed face'))
        for _ in range(2):
            with self.assertRaisesRegex(ValueError, 'outside trimmed face'):
                cache.build(key, source, support, rejected)
        rejected.assert_called_once()
        work = Mock(return_value='native exact curve')
        self.assertEqual(cache.build(key, source, edited, work), 'native exact curve')
        self.assertEqual(cache.build(key, source, edited, work), 'native exact curve')
        work.assert_called_once()
        cache.begin(('vector', -1))
        self.assertEqual(cache.build(key, source, edited, work), 'native exact curve')
        self.assertEqual(work.call_count, 2)
        cache.build(('other-curve', 'feature', 0), source, edited, work)
        cache.build(('third-curve', 'feature', 0), source, edited, work)
        self.assertEqual(len(cache.entries), 2)
        self.assertNotIn(key, cache.entries)
        cache.reset()
        self.assertEqual(cache.entries, {})


class ProjectionPairDockTest(TestCase):
    @classmethod
    def setUpClass(cls):
        target_fixture.ProjectionTargetFeaturesTest.setUpClass()

    open_session = target_fixture.ProjectionTargetFeaturesTest.open_session
    click = target_fixture.ProjectionTargetFeaturesTest.click
    switch = target_fixture.ProjectionTargetFeaturesTest.switch

    def test_failed_native_pairs_stay_read_only_and_clear_after_user_removes_target(self):
        self.open_session(small=True, many=True)
        dock = SketchProjectionPairReview({self.first.id: self.first.name, self.second.id: self.second.name})
        self.addCleanup(dock.close)
        dock.attach(self.session)
        before = self.manager.history_edit_graph.to_data()
        self.click(0., 0., 0.)
        self.assertTrue(dock.isHidden())
        self.switch(self.second)
        self.click(0., 0., -4.)
        self.assertFalse(dock.isHidden())
        self.assertEqual(dock.summary.text(), '2 of 4 projection pairs failed. No curves have been applied.')
        self.assertEqual(dock.pairs.topLevelItemCount(), 4)
        first_failure = dock.pairs.currentItem()
        self.assertIn('Lower support', first_failure.text(0))
        self.assertEqual(first_failure.text(1), 'Rejected')
        self.assertNotEqual(dock.details.text(), '')
        self.assertEqual(dock.details.text(), first_failure.data(0, QtCore.Qt.UserRole))
        ready = dock.pairs.topLevelItem(0)
        dock.pairs.setCurrentItem(ready)
        self.assertEqual(ready.text(1), '1 projected edges')
        self.assertIn('waits for every pair', dock.details.text())
        self.assertFalse(self.session.confirm())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertFalse(self.review.rows.topLevelItemCount())
        self.assertTrue(self.session.remove_target_face((self.second.id, 0)))
        self.assertTrue(dock.isHidden())
        self.assertEqual(len(self.session.preview_links), 2)
        self.assertTrue(self.session.confirm())
        self.assertEqual(len(self.manager.history_edit_graph.feature_step(self.receiver.id).parameters['links']), 2)

    def reviews(self, *, small=False, many=True):
        self.open_session(small=small, many=many)
        dock = SketchProjectionPairReview({self.first.id: self.first.name, self.second.id: self.second.name})
        self.addCleanup(dock.close)
        dock.attach(self.session)
        dock.set_show_all(True)
        self.click(0., 0., 0.)
        self.switch(self.second)
        self.click(0., 0., -4.)
        return dock

    def set_include(self, dock, index, enabled):
        row = dock.pairs.topLevelItem(index)
        row.setCheckState(2, QtCore.Qt.Checked if enabled else QtCore.Qt.Unchecked)
        QtWidgets.QApplication.processEvents()

    def test_explicit_diagonal_selection_stores_only_the_named_included_pairs(self):
        from UI.model.project_to_surface import surface_projection_target_id

        dock = self.reviews()
        before = self.manager.history_edit_graph.to_data()
        sources = tuple(self.session.sources)
        self.assertEqual(dock.pairs.topLevelItemCount(), 4)
        self.assertTrue(all(dock.pairs.topLevelItem(i).checkState(2) == QtCore.Qt.Checked for i in range(4)))
        self.set_include(dock, 1, False)
        self.set_include(dock, 2, False)
        self.assertEqual(len(self.session.preview_links), 2)
        self.assertEqual(dock.pairs.topLevelItem(2).text(1), 'Excluded')
        self.assertIn('Excluded by you: 2', dock.summary.text())
        self.assertEqual([(row.source_number, row.target_name) for row in self.session.review_rows],
                         [(1, self.first.name), (2, self.second.name)])
        dock.set_show_all(False)
        self.assertFalse(dock.isHidden())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertTrue(self.session.confirm())
        linked = self.manager.history_edit_graph.feature_step(self.receiver.id).parameters['links']
        self.assertEqual([(item['curve'], surface_projection_target_id(item)) for item in linked],
                         [(sources[0], self.first.id), (sources[1], self.second.id)])
        self.assertFalse(self.session.excluded_pairs)
        self.assertTrue(dock.isHidden())
        self.manager.stop_sketch_modifier()
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertFalse(self.manager.undo_solid())

    def test_unchecking_a_bad_pair_never_ignores_other_included_failures(self):
        dock = self.reviews(small=True)
        before = self.manager.history_edit_graph.to_data()
        self.set_include(dock, 1, False)
        self.assertIn('1 of 3 projection pairs failed', dock.summary.text())
        self.assertFalse(self.session.confirm())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.set_include(dock, 3, False)
        self.assertEqual(len(self.session.preview_links), 2)
        self.assertFalse(any(row.included and not row.usable for row in self.session.pair_findings))
        self.set_include(dock, 1, True)
        self.assertFalse(self.session.confirm())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)

    def test_removing_and_reselecting_target_restores_default_inclusion(self):
        dock = self.reviews(many=False)
        self.set_include(dock, 1, False)
        self.assertEqual(len(self.session.excluded_pairs), 1)
        self.assertTrue(self.session.remove_target_face((self.second.id, 0)))
        self.assertFalse(self.session.excluded_pairs)
        self.click(0., 0., -4.)
        self.assertEqual(dock.pairs.topLevelItem(1).checkState(2), QtCore.Qt.Checked)
        self.set_include(dock, 0, False)
        self.set_include(dock, 1, False)
        self.assertFalse(self.session.preview_links)
        self.assertFalse(self.session.confirm())
        self.assertFalse(self.manager.undo_solid())
        self.set_include(dock, 0, True)
        self.assertEqual(len(self.session.preview_links), 1)
        self.assertTrue(self.session.confirm())


    def test_batch_curve_and_face_shortcuts_filter_by_exact_row_and_restore_every_pair(self):
        dock = self.reviews()
        before = self.manager.history_edit_graph.to_data()
        source = self.session.sources[1]
        # Face 1 exists on both target features; keep only this exact feature.
        dock.pairs.setCurrentItem(dock.pairs.topLevelItem(3))
        self.assertTrue(dock.only_source.isEnabled())
        self.assertTrue(dock.only_target.isEnabled())
        dock.only_target.click()
        self.assertEqual([row.target_id for row in self.session.pair_findings if row.included],
                         [self.second.id, self.second.id])
        self.assertTrue(dock.include_all.isEnabled())
        self.assertEqual(dock.pairs.currentItem().data(2, QtCore.Qt.UserRole), (source, self.second.id, 0))
        dock.only_source.click()
        self.assertEqual([row.source_key for row in self.session.pair_findings if row.included], [source, source])
        self.assertEqual({row.target_id for row in self.session.pair_findings if row.included},
                         {self.first.id, self.second.id})
        dock.include_all.click()
        self.assertEqual(len(self.session.preview_links), 4)
        self.assertFalse(dock.include_all.isEnabled())
        self.assertEqual(self.manager.history_edit_graph.to_data(), before)
        self.assertFalse(self.manager.undo_solid())

    def test_checkbox_keeps_qt_item_alive_until_signal_returns_but_changes_apply_scope_immediately(self):
        dock = self.reviews(many=False)
        row = dock.pairs.topLevelItem(1)
        key = tuple(row.data(2, QtCore.Qt.UserRole))
        row.setCheckState(2, QtCore.Qt.Unchecked)
        # The preview model is already updated, but Qt still owns the sender.
        self.assertIn(key, self.session.excluded_pairs)
        self.assertEqual(len(self.session.preview_links), 1)
        self.assertEqual(tuple(row.data(2, QtCore.Qt.UserRole)), key)
        self.assertTrue(self.session.confirm())
        QtWidgets.QApplication.processEvents()
        self.assertFalse(self.session.excluded_pairs)
        self.assertTrue(dock.isHidden())


    def test_rechecking_the_same_faces_does_not_recompute_native_projection_pairs(self):
        dock = self.reviews()
        self.assertEqual(len(self.session.preview_links), 4)
        with patch.object(self.session, '_build_link', wraps=self.session._build_link) as calculate:
            self.set_include(dock, 1, False)
            self.set_include(dock, 1, True)
            dock.pairs.setCurrentItem(dock.pairs.topLevelItem(2))
            dock.only_source.click()
            dock.include_all.click()
            calculate.assert_not_called()
            self.session.settings = lambda: ('vector', (.2, 0., -1.))
            self.session.refresh_preview()
            self.assertEqual(calculate.call_count, 4)
            self.assertEqual(len(self.session.preview_links), 4)
            self.assertTrue(all(item['vector'][0] > 0. for item in self.session.preview_links))


    def test_same_graph_support_change_notifies_exact_pairs_and_never_reuses_stale_geometry(self):
        from UI.model.project_to_surface import surface_projection_target_id

        self.reviews(many=False)
        graph = self.manager.history_edit_graph
        upper_plane = graph.feature_step(graph.feature_step(self.first.input_id).input_id)
        old_sizes = [geometry.edges[0][1].center().Z for geometry in self.session.preview_geometry]
        self.assertEqual(old_sizes, [0., -4.])
        support_ids = (self.first.id, self.second.id)
        old_shapes = {feature: graph.results[feature] for feature in support_ids}
        with patch.object(self.session, '_build_link', wraps=self.session._build_link) as native:
            graph.edit(upper_plane.id, parameters={'origin': [0., 0., 1.5]})
            self.session.refresh_preview()
            rebuilt = {(feature, 0) for feature in support_ids if graph.results[feature] is not old_shapes[feature]}
            self.assertIn((self.first.id, 0), rebuilt)
            self.assertEqual({call.args[0] for call in native.call_args_list}, rebuilt)
            self.assertEqual([geometry.edges[0][1].center().Z for geometry in self.session.preview_geometry],
                             [1.5, -4.])
        self.assertTrue(self.session.confirm())
        linked = self.manager.history_edit_graph.feature_step(self.receiver.id).parameters['links']
        self.assertEqual([surface_projection_target_id(record) for record in linked], [self.first.id, self.second.id])
