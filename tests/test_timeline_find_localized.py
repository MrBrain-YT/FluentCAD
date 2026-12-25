"""Canonical localized Timeline search does not rename model features."""
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from PySide6 import QtCore, QtTest, QtWidgets

import test_timeline_reference_ui as layout_fixture
from test_surface_extrude_chain import design as surface_design
from test_timeline_component_scope import design as component_design
from UI.main.shell_language import ShellLanguage
from UI.main.theme import apply_theme
from UI.main.timeline_find_dialog import TimelineFindDialog, timeline_search_rows
from UI.model.feature_graph import Feature
from UI.model.timeline_component_scope import timeline_components


class LocalizedTimelineFindTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def layout(self):
        owner, sketch, body = layout_fixture.TimelineReferenceTest.layout(self)
        graph = owner.action_manager.parametric_graph.replacing(replace(body, name='Кожух'))
        ordinary = Feature.create('Extrude', 'extrude', {'distance': 3}, sketch.id)
        graph = graph.inserting(len(graph.features), [ordinary])
        manager = owner.action_manager
        manager.parametric_graph = graph
        owner.shell_language = ShellLanguage(owner)
        owner.shell_language.locale = 'Russian'
        self.addCleanup(self.app.setPalette, self.app.palette())
        apply_theme(owner.window, True, False)
        owner.refresh_timeline()
        return owner, graph, sketch, body, ordinary

    @staticmethod
    def matching_ids(dialog, query):
        dialog.search.setText(query)
        return [dialog.results.item(i).data(QtCore.Qt.UserRole) for i in range(dialog.results.count())]

    def test_solid_query_uses_ribbon_name_and_saved_name_without_renaming_either_row(self):
        owner, graph, _, named, ordinary = self.layout()
        dialog = TimelineFindDialog(timeline_search_rows(graph), owner.window, translate=owner.shell_language.text)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(self.matching_ids(dialog, 'ВЫДАВЛИВАНИЕ'), [named.id, ordinary.id])
        self.assertEqual(self.matching_ids(dialog, 'выдавливание кожух'), [named.id])
        self.assertIn('Кожух', dialog.results.item(0).text())
        self.assertNotIn('Выдавливание', dialog.results.item(0).text())
        self.assertEqual(self.matching_ids(dialog, 'EXTRUDE кожух'), [named.id])
        self.assertEqual(self.matching_ids(dialog, 'кожух'), [named.id])
        self.assertEqual(graph.feature_step(named.id).name, 'Кожух')
        self.assertEqual(graph.feature_step(ordinary.id).name, 'Extrude')

    def test_surface_extrude_uses_the_surface_command_not_the_solid_alias(self):
        graph, _, surface = surface_design()
        graph = graph.inserting(len(graph.features), [replace(surface, name='Оснастка')])
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        language = ShellLanguage(owner)
        language.locale = 'Russian'
        dialog = TimelineFindDialog(timeline_search_rows(graph), owner.window, translate=language.text)
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(self.matching_ids(dialog, 'выдавить поверхность оснастка'), [surface.id])
        self.assertEqual(self.matching_ids(dialog, 'выдавливание'), [])
        self.assertEqual(self.matching_ids(dialog, 'extrude surface'), [surface.id])

    def test_localized_operation_matches_component_filter_without_changing_id_or_english_query(self):
        graph, steps, a, b = component_design()
        graph = graph.replacing(replace(steps['a'], parameters={**steps['a'].parameters, 'name': 'Рама'}))
        graph = graph.replacing(replace(steps['move_a'], name='Гнездо'))
        scope = timeline_components(graph)
        filtered = set(scope.affiliations) - scope.visible(b)
        owner = type('Host', (), {'window': QtWidgets.QWidget()})()
        self.addCleanup(owner.window.deleteLater)
        language = ShellLanguage(owner)
        language.locale = 'Russian'
        dialog = TimelineFindDialog(timeline_search_rows(graph, scope, filtered), owner.window, translate=language.text)
        self.addCleanup(dialog.deleteLater)
        operation = steps['move_a'].id
        self.assertEqual(self.matching_ids(dialog, 'переместить рама гнездо'), [operation])
        hidden = dialog.results.item(0).toolTip()
        self.assertIn(language.text('Hidden by the active component filter. Show in Timeline will reveal this step.'), hidden)
        dialog.only_visible.setChecked(True)
        self.assertEqual(dialog.results.count(), 0)
        dialog.only_visible.setChecked(False)
        self.assertEqual(self.matching_ids(dialog, 'move рама гнездо'), [operation])

    def test_actual_find_reveals_collapsed_extrude_without_moving_marker_or_creating_undo(self):
        owner, graph, sketch, target, _ = self.layout()
        manager = owner.action_manager
        timeline = owner.timeline_widget
        group = {'name': 'Профиль и тело', 'features': [sketch.id, target.id], 'collapsed': True}
        owner.timeline_groups = [group]
        owner.apply_timeline_groups()
        marker = timeline.marker_row
        self.assertEqual(marker, len(graph.features))
        baseline = graph.to_data()
        undo = list(manager.graph_undo)
        item = next(timeline.item(i) for i in range(1, timeline.count())
                    if timeline.item(i).data(QtCore.Qt.UserRole) == target.id)
        self.assertTrue(item.isHidden())

        def choose(dialog):
            self.assertEqual(self.matching_ids(dialog, 'выдавливание кожух'), [target.id])
            QtTest.QTest.keyClick(dialog.search, QtCore.Qt.Key_Return)
            return dialog.result()

        with patch.object(TimelineFindDialog, 'exec', choose):
            self.assertTrue(owner.find_timeline_feature())
        self.assertFalse(group['collapsed'])
        self.assertFalse(item.isHidden())
        self.assertIs(timeline.currentItem(), item)
        self.assertEqual(timeline.marker_row, marker)
        self.assertIs(manager.parametric_graph, graph)
        self.assertEqual(graph.to_data(), baseline)
        self.assertEqual(manager.graph_undo, undo)

    def test_cancel_keeps_collapsed_group_selection_and_marker(self):
        owner, graph, sketch, target, _ = self.layout()
        timeline = owner.timeline_widget
        group = {'name': 'Профиль и тело', 'features': [sketch.id, target.id], 'collapsed': True}
        owner.timeline_groups = [group]
        owner.apply_timeline_groups()
        marker = timeline.marker_row
        selected = timeline.currentItem()
        before = graph.to_data()

        def cancel(dialog):
            self.assertEqual(self.matching_ids(dialog, 'выдавливание кожух'), [target.id])
            dialog.reject()
            return dialog.result()

        with patch.object(TimelineFindDialog, 'exec', cancel):
            self.assertFalse(owner.find_timeline_feature())
        self.assertTrue(group['collapsed'])
        self.assertEqual(timeline.marker_row, marker)
        self.assertIs(timeline.currentItem(), selected)
        self.assertEqual(graph.to_data(), before)

    def test_finder_is_still_unavailable_at_a_locked_history_preview_marker(self):
        owner, graph, _, _, _ = self.layout()
        manager = owner.action_manager
        manager.interaction_locked = True
        timeline = owner.timeline_widget
        timeline.set_marker_row(2)
        selected = timeline.currentItem()
        before = graph.to_data()
        with patch.object(TimelineFindDialog, 'exec', side_effect=AssertionError('Finder opened while locked')):
            self.assertFalse(owner.find_timeline_feature())
        self.assertEqual(timeline.marker_row, 2)
        self.assertIs(timeline.currentItem(), selected)
        self.assertEqual(graph.to_data(), before)
