"""Evaluated occurrence membership and view filtering without changing history."""

from dataclasses import replace
import unittest

from UI.model.component_graph import build_component_primitive, new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.timeline_component_scope import component_color, timeline_components


def design(*, with_transfer=False):
    plate = Feature.create('Root plate', 'primitive', {'type': 'box', 'dimensions': [4., 10., 2.]})
    # Deliberately duplicate user-visible names: occurrence IDs, not text, are authoritative.
    a = Feature.create('Component A', 'component_create', new_component_parameters('Part'))
    b = Feature.create('Component B', 'component_create', new_component_parameters('Part'))
    graph = FeatureGraph([plate, a, b])
    occ_a, occ_b = (step.parameters['occurrence_id'] for step in (a, b))
    graph = build_component_primitive(graph, occ_a, 'box', [3., 3., 3.], [-12., 0., 0.])
    birth_a, assignment_a = graph.features[-2:]
    graph = build_component_primitive(graph, occ_b, 'cylinder', [2., 4.], [12., 0., 0.])
    birth_b, assignment_b = graph.features[-2:]
    body_a, body_b = f'body:{birth_a.id}', f'body:{birth_b.id}'
    move_a = Feature.create('Move A', 'move', {'body_targets': [body_a], 'translation': [0., 0., 3.]},
                            graph.latest_solid_id)
    graph = graph.inserting(len(graph.features), [move_a])
    both = Feature.create('Move both', 'move', {'body_targets': [body_a, body_b], 'translation': [0., 2., 0.]},
                          graph.latest_solid_id)
    graph = graph.inserting(len(graph.features), [both])
    root = Feature.create('Root datum', 'datum_plane', {'origin': [0., 0., 10.]})
    graph = graph.inserting(len(graph.features), [root])
    if with_transfer:
        transfer = Feature.create('Transfer A to B', 'component_assign', {'body_ids': [body_a], 'destination': b.id},
                                  graph.latest_solid_id)
        graph = graph.inserting(len(graph.features), [transfer])
        new_move = Feature.create('Move transferred body', 'move', {'body_targets': [body_a], 'translation': [0., 0., 1.]},
                                  graph.latest_solid_id)
        graph = graph.inserting(len(graph.features), [new_move])
    else:
        transfer = new_move = None
    ids = {key: value for key, value in locals().items() if isinstance(value, Feature)}
    return graph, ids, occ_a, occ_b


class TimelineComponentScopeTest(unittest.TestCase):
    def test_exact_membership_uses_native_changes_not_whole_assembly_or_names(self):
        graph, steps, a, b = design(with_transfer=True)
        data = graph.to_data()
        projection = timeline_components(graph)
        expected = {'a': {a}, 'b': {b}, 'birth_a': {a}, 'birth_b': {b}, 'assignment_a': {a},
                    'assignment_b': {b}, 'move_a': {a}, 'both': {a, b}, 'transfer': {a, b}, 'new_move': {b}}
        for label, occurrences in expected.items():
            entry = projection.affiliations[steps[label].id]
            self.assertEqual(set(entry.occurrences), occurrences, label)
            self.assertFalse(entry.keep_visible, label)
        for label in ('plate', 'root'):
            self.assertTrue(projection.affiliations[steps[label].id].keep_visible)
        visible = projection.visible(a)
        self.assertIn(steps['move_a'].id, visible)
        self.assertIn(steps['both'].id, visible)
        self.assertIn(steps['root'].id, visible)
        self.assertNotIn(steps['birth_b'].id, visible)
        # Shared assignment retains both participating component definitions in context.
        self.assertIn(steps['b'].id, visible)
        self.assertNotIn(steps['new_move'].id, visible)
        self.assertEqual(graph.to_data(), data)
        self.assertEqual(projection.names[a], projection.names[b])
        self.assertEqual(projection.swatches(steps['birth_a'].id), (component_color(a),))
        self.assertEqual(set(projection.swatches(steps['both'].id)), {component_color(a), component_color(b)})

    def test_blocked_or_uncertified_steps_are_never_filtered(self):
        graph, steps, a, b = design()
        parked = graph.with_suppression([steps['assignment_b'].id, steps['move_a'].id], True)
        projection = timeline_components(parked)
        for key in ('move_a', 'assignment_b', 'birth_b'):
            entry = projection.affiliations[steps[key].id]
            self.assertTrue(entry.keep_visible, key)
            self.assertIn(steps[key].id, projection.visible(a), key)
        self.assertIn(steps['both'].id, projection.visible(a))
        self.assertEqual(projection.visible('no-longer-present'), set(projection.affiliations))
        edited = graph.replacing(replace(steps['a'], parameters={**steps['a'].parameters, 'name': 'Renamed'}))
        self.assertEqual(timeline_components(edited).colors[a], timeline_components(graph).colors[a])

    def test_root_context_and_non_adjacent_first_assignment_are_not_retroactive(self):
        graph, steps, a, b = design()
        functions = graph.features
        old_birth = steps['birth_b']
        original_assignment = steps['assignment_b']
        index = next(i for i, step in enumerate(functions) if step.id == original_assignment.id)
        plane = Feature.create('Intervening datum', 'datum_plane', {})
        variant = graph.inserting(index, [plane])
        scope = timeline_components(variant)
        self.assertTrue(scope.affiliations[old_birth.id].keep_visible)
        self.assertEqual(scope.affiliations[old_birth.id].occurrences, ())
        self.assertFalse(scope.affiliations[steps['birth_a'].id].keep_visible)
        self.assertIn(old_birth.id, scope.visible(a))


class TimelineRangeModelTest(unittest.TestCase):
    def test_move_range_once_keeps_order_and_rejects_reversing_suppressed_dependency(self):
        independent = Feature.create('Independent', 'datum_plane', {'origin': [7., 8., 9.]})
        datum = Feature.create('Support', 'datum_plane', {'origin': [0., 0., 3.]})
        sketch = Feature.create('Retained sketch', 'rectangle_sketch', {'width': 2., 'height': 4.}, datum.id)
        suffix = Feature.create('End', 'datum_plane', {'origin': [0., 2., 0.]})
        graph = FeatureGraph([independent, datum, sketch, suffix])
        target = graph.reordered_range(1, 2, 0)
        self.assertEqual([item.id for item in target.features], [datum.id, sketch.id, independent.id, suffix.id])
        self.assertAlmostEqual(target.results[sketch.id].center().Z, 3.)
        self.assertEqual([item.id for item in graph.features], [independent.id, datum.id, sketch.id, suffix.id])
        self.assertIs(graph.reordered_range(1, 2, 3), graph)
        suppressed = graph.with_suppression([sketch.id], True)
        with self.assertRaisesRegex(ValueError, 'must remain after its source'):
            suppressed.reordered_range(2, 3, 0)
        with self.assertRaisesRegex(ValueError, 'must remain after its source'):
            graph.reordered_range(0, 1, 4)

    def test_crossing_an_exact_component_assignment_is_not_admitted(self):
        graph, steps, _a, _b = design()
        row = next(i for i, step in enumerate(graph.features) if step.id == steps['birth_a'].id)
        with self.assertRaisesRegex(ValueError, 'component assignment'):
            graph.reordered_range(row, row + 1, len(graph.features))


class TimelineComponentViewportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6 import QtWidgets
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def layout(self):
        from test_timeline_rollback_edit import TimelineRollbackEditTest
        from unittest.mock import Mock

        owner, _, _ = TimelineRollbackEditTest.layout(self)
        owner.report_status = Mock()
        owner.timeline_groups = []
        graph, steps, a, b = design()
        owner.action_manager.install_parametric_graph(graph, reset_history=True)
        owner.window.resize(1000, 320)
        owner.window.show()
        self.app.processEvents()
        return owner, graph, steps, a, b

    @staticmethod
    def rows(owner):
        from PySide6 import QtCore
        timeline = owner.timeline_widget
        return {timeline.item(row).data(QtCore.Qt.UserRole): row for row in range(1, timeline.count())}

    def test_actual_actions_filter_swatches_and_find_without_rebuild_or_history_changes(self):
        from UI.main.timeline_widget import COMPONENT_SWATCH_ROLE, FILTER_HIDDEN_ROLE

        owner, graph, steps, a, b = self.layout()
        timeline = owner.timeline_widget
        manager = owner.action_manager
        original = graph.to_data()
        selected_rows = self.rows(owner)
        self.assertEqual(timeline.marker_row, len(graph.features))
        self.assertTrue(owner.timeline_filter_action.isEnabled())
        self.assertTrue(owner.timeline_swatches_action.isEnabled())
        owner.timeline_swatches_action.trigger()
        owner.timeline_filter_action.trigger()  # Root still shows the whole design.
        self.assertTrue(all(not timeline.item(row).isHidden() for row in selected_rows.values()))
        self.assertTrue(owner.activate_component_context(a))
        self.assertFalse(timeline.can_reorder())
        self.assertEqual(self.rows(owner), selected_rows)
        row_a = timeline.item(selected_rows[steps['birth_a'].id])
        row_b = timeline.item(selected_rows[steps['birth_b'].id])
        self.assertFalse(row_a.isHidden())
        self.assertTrue(row_b.isHidden())
        self.assertTrue(row_b.data(FILTER_HIDDEN_ROLE))
        self.assertEqual(row_a.data(COMPONENT_SWATCH_ROLE), [component_color(a)])
        from PySide6 import QtGui
        timeline.scrollToItem(row_a)
        self.app.processEvents()
        color = QtGui.QColor(component_color(a)).rgb()
        view = timeline.viewport().grab()
        pixels = view.toImage()
        item_rect = timeline.visualItemRect(row_a)
        dpr = view.devicePixelRatio()
        self.assertTrue(any(pixels.pixel(x, y) == color
                            for x in range(max(0, round(item_rect.left() * dpr)), min(pixels.width(), round(item_rect.right() * dpr)))
                            for y in range(max(0, round((item_rect.bottom() - 13) * dpr)),
                                           min(pixels.height(), round((item_rect.bottom() - 10) * dpr)))))
        comp = owner.model_browser.object_rows['component', a]
        self.assertEqual(comp.data(0, owner.model_browser.COMPONENT_SWATCH_ROLE), component_color(a))
        self.assertIsNone(comp.data(0, owner.model_browser.APPEARANCE_ROLE))
        self.assertTrue(owner.reveal_timeline_feature(steps['birth_b'].id))
        self.assertFalse(row_b.isHidden())
        self.assertEqual(timeline.currentRow(), selected_rows[steps['birth_b'].id])
        self.assertEqual(timeline.marker_row, len(graph.features))
        self.assertTrue(owner.timeline_filter_action.isChecked())
        self.assertTrue(owner.activate_component_context(b))
        self.assertFalse(row_b.isHidden())
        self.assertTrue(row_a.isHidden())
        owner.timeline_swatches_action.trigger()
        self.assertIsNone(row_b.data(COMPONENT_SWATCH_ROLE))
        self.assertIsNone(owner.model_browser.object_rows['component', b].data(0, owner.model_browser.COMPONENT_SWATCH_ROLE))
        self.assertEqual(manager.parametric_graph.to_data(), original)
        self.assertFalse(manager.graph_undo)
        self.assertTrue(owner.activate_component_context(None))
        self.assertTrue(all(not timeline.item(row).isHidden() for row in selected_rows.values()))

    def test_collapsed_group_range_move_keeps_dependency_and_one_undo(self):
        from PySide6 import QtCore
        from UI.main.timeline_widget import GROUP_BOUNDARY_ROLE

        owner, _graph, _, _a, _b = self.layout()
        manager = owner.action_manager
        initial = Feature.create('First', 'datum_plane', {})
        plane = Feature.create('Group support', 'datum_plane', {'origin': [0., 0., 3.]})
        sketch = Feature.create('Group sketch', 'rectangle_sketch', {'width': 2., 'height': 3.}, plane.id)
        last = Feature.create('Last', 'datum_plane', {})
        graph = FeatureGraph([initial, plane, sketch, last])
        manager.install_parametric_graph(graph, reset_history=True, allow_empty=True)
        owner.timeline_groups = [{'name': 'Pair', 'features': [plane.id, sketch.id], 'collapsed': True}]
        owner.apply_timeline_groups()
        view = owner.timeline_widget
        view.setCurrentRow(2, QtCore.QItemSelectionModel.ClearAndSelect)
        self.assertEqual(view.selected_drag_range(), (2, 3))
        self.assertEqual(view.item(2).data(GROUP_BOUNDARY_ROLE), 3)
        view.range_move_requested.emit(2, 3, 1)
        self.assertEqual([item.id for item in manager.parametric_graph.features],
                         [plane.id, sketch.id, initial.id, last.id])
        self.assertEqual(view.currentRow(), 1)
        self.assertEqual(view.marker_row, 4)
        self.assertEqual(len(manager.graph_undo), 1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.parametric_graph.to_data(), graph.to_data())
        self.assertEqual(owner.timeline_groups[0]['features'], [plane.id, sketch.id])

    def test_find_matches_participating_components_and_can_include_filtered_steps(self):
        from UI.main.timeline_find_dialog import TimelineFindDialog, timeline_search_rows

        graph, steps, a, b = design()
        updated = graph.replacing(replace(steps['b'], parameters={**steps['b'].parameters, 'name': 'Housing'}))
        scope = timeline_components(updated)
        filtered = set(scope.affiliations) - scope.visible(a)
        rows = timeline_search_rows(updated, scope, filtered)
        panel = TimelineFindDialog(rows)
        self.addCleanup(panel.close)
        panel.search.setText('housing cylinder')
        self.assertEqual(panel.results.count(), 1)
        self.assertIn('Housing', panel.results.item(0).text())
        self.assertIn('Hidden by the active component filter', panel.results.item(0).toolTip())
        panel.only_visible.setChecked(True)
        self.assertEqual(panel.results.count(), 0)
        panel.only_visible.setChecked(False)
        panel.accept_selected()
        self.assertEqual(panel.feature_id, steps['birth_b'].id)

    def test_group_boundary_and_warning_stay_correct_with_filter_hidden_neighbors(self):
        from UI.main.timeline_widget import ERROR_ROLE, FILTER_HIDDEN_ROLE, GROUP_ALERT_ROLE, GROUP_ROLE

        owner, graph, steps, a, b = self.layout()
        timeline = owner.timeline_widget
        rows = self.rows(owner)
        # Group only the two A body steps. The subsequent B creation is filtered,
        # not part of this collapsed group's boundary.
        group = {'name': 'A body', 'features': [steps['birth_a'].id, steps['assignment_a'].id], 'collapsed': True}
        owner.timeline_groups = [group]
        owner.timeline_filter_action.setChecked(True)
        owner.activate_component_context(a)
        first, end, unrelated = [rows[steps[name].id] for name in ('birth_a', 'assignment_a', 'birth_b')]
        header = timeline.item(first)
        self.assertEqual(header.data(GROUP_ROLE), 'collapsed')
        self.assertTrue(timeline.item(unrelated).data(FILTER_HIDDEN_ROLE))
        self.assertNotEqual(timeline.group_boundary(first), unrelated)
        self.assertEqual(timeline.group_boundary(first), end)
        timeline.item(end).setData(ERROR_ROLE, True)
        owner.apply_timeline_groups()
        self.assertTrue(timeline.item(end).isHidden())
        self.assertEqual(header.data(GROUP_ALERT_ROLE), 'error')
        self.assertIn('contains steps that need attention', header.toolTip())
        owner.move_history_marker(end)
        self.assertEqual(timeline.marker_row, end)
        self.assertEqual(owner.timeline_preview.solid_id, steps['birth_a'].id)
        self.assertIs(timeline.marker_item(end), header)
        # Numeric scrubbing can still reach filtered history exactly.
        owner.seek_history(unrelated)
        self.assertEqual(timeline.marker_row, unrelated)
        self.assertEqual(owner.timeline_preview.solid_id, steps['birth_b'].id)
        owner.step_timeline(1)
        self.assertGreater(timeline.marker_row, unrelated)
        self.assertFalse(timeline.item(timeline.marker_row).data(FILTER_HIDDEN_ROLE))
        owner.move_history_marker(timeline.count() - 1)
        self.assertIsNone(owner.timeline_preview)
        self.assertIs(owner.action_manager.parametric_graph, graph)
        self.assertFalse(owner.action_manager.graph_undo)


if __name__ == '__main__':
    unittest.main()
