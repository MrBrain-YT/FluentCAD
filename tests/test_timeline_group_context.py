"""Regression coverage for callbacks outliving their originating document."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtCore, QtWidgets

import test_timeline_reference_ui as fixtures


class TimelineGroupContextTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def layout(self, collapsed):
        fixture = fixtures.TimelineReferenceTest()
        fixture.app = self.app
        owner, sketch, body = fixture.layout()
        self.addCleanup(fixture.doCleanups)
        owner.documents = SimpleNamespace(current=object())
        owner.panel_inputs = Mock()
        group = {'name': 'Original pair', 'features': [sketch.id, body.id], 'collapsed': collapsed}
        owner.timeline_groups = [group]
        owner.apply_timeline_groups()
        return owner, group

    @staticmethod
    def menu_actions(menu):
        for action in menu.actions():
            yield action
            if (child := action.menu()) is not None:
                yield from TimelineGroupContextTest.menu_actions(child)

    def trigger(self, owner, collapsed, label, before):
        def choose(menu, position):
            action = next(a for a in self.menu_actions(menu) if a.text() == label)
            before()
            action.trigger()
            return action

        with patch.object(owner, 'execute_timeline_menu', side_effect=choose):
            if collapsed:
                owner.collapsed_timeline_group_menu(2, QtCore.QPoint())
            else:
                owner.parametric_context_menu(1, QtCore.QPoint())

    def test_stale_menu_does_not_change_visibility_or_remove_wrapper(self):
        for collapsed in (False, True):
            for label in ('Expand Group' if collapsed else 'Collapse', 'Ungroup'):
                with self.subTest(collapsed=collapsed, label=label):
                    owner, group = self.layout(collapsed)
                    before = dict(group)
                    self.trigger(owner, collapsed, label, lambda: setattr(owner.documents, 'current', object()))
                    self.assertEqual(owner.timeline_groups, [before])

    def test_stale_menu_does_not_open_group_rename_dialog(self):
        owner, group = self.layout(True)
        owner.panel_inputs.getText.return_value = ('Other project', True)
        self.trigger(owner, True, 'Rename Group…', lambda: setattr(owner.documents, 'current', object()))
        owner.panel_inputs.getText.assert_not_called()
        self.assertEqual(group['name'], 'Original pair')

    def test_rename_checks_current_document_again_after_dialog(self):
        owner, group = self.layout(False)

        def rename(*args, **kwargs):
            owner.documents.current = object()
            return 'Other project', True

        owner.panel_inputs.getText.side_effect = rename
        self.trigger(owner, False, 'Rename…', lambda: None)
        owner.panel_inputs.getText.assert_called_once()
        self.assertEqual(group['name'], 'Original pair')

    def test_current_menu_still_renames_and_toggles_the_group(self):
        owner, group = self.layout(True)
        original = owner.action_manager.parametric_graph.to_data()
        owner.panel_inputs.getText.return_value = ('  Reviewed pair  ', True)
        self.trigger(owner, True, 'Rename Group…', lambda: None)
        self.assertEqual(group['name'], 'Reviewed pair')
        self.trigger(owner, True, 'Expand Group', lambda: None)
        self.assertFalse(group['collapsed'])
        self.assertEqual(owner.timeline_groups, [group])
        self.assertEqual(owner.action_manager.parametric_graph.to_data(), original)

    def test_create_group_checks_selection_again_after_name_prompt(self):
        owner, group = self.layout(False)
        owner.timeline_groups.clear()
        owner.apply_timeline_groups()
        timeline = owner.timeline_widget
        for row in (2, 3):
            timeline.item(row).setSelected(True)

        def changed_selection(*args, **kwargs):
            timeline.item(3).setSelected(False)
            return 'Unexpected range', True

        owner.panel_inputs.getText.side_effect = changed_selection
        self.trigger(owner, False, 'Create Group', lambda: None)
        owner.panel_inputs.getText.assert_called_once()
        self.assertEqual(owner.timeline_groups, [])

        timeline.item(3).setSelected(True)
        owner.panel_inputs.getText.side_effect = None
        owner.panel_inputs.getText.return_value = ('New pair', True)
        self.trigger(owner, False, 'Create Group', lambda: None)
        self.assertEqual(owner.timeline_groups, [{**group, 'name': 'New pair'}])

    def test_new_history_graph_invalidates_existing_group_menu(self):
        owner, group = self.layout(True)
        graph = owner.action_manager.parametric_graph
        replacement = type(graph).from_data(graph.to_data(), previous=graph)
        self.trigger(owner, True, 'Expand Group',
                     lambda: setattr(owner.action_manager, 'parametric_graph', replacement))
        self.assertTrue(group['collapsed'])
        self.assertIs(owner.action_manager.parametric_graph, replacement)

    def test_new_group_with_equal_contents_is_not_the_original_selection(self):
        owner, group = self.layout(True)
        replacement = dict(group)
        self.trigger(owner, True, 'Ungroup', lambda: setattr(owner, 'timeline_groups', [replacement]))
        self.assertEqual(len(owner.timeline_groups), 1)
        self.assertIs(owner.timeline_groups[0], replacement)

    def test_collapsed_marker_and_suppression_ignore_old_document(self):
        for label, destination in (('Roll History Marker Here', 'move_history_marker'),
                                   ('Suppress Group', 'apply_timeline_suppression')):
            with self.subTest(label=label):
                owner, _ = self.layout(True)

                def choose(menu, position):
                    owner.documents.current = object()
                    return next(a for a in menu.actions() if a.text() == label)

                with (patch.object(owner, 'execute_timeline_menu', side_effect=choose),
                      patch.object(owner, destination) as callback):
                    owner.collapsed_timeline_group_menu(2, QtCore.QPoint())
                callback.assert_not_called()
