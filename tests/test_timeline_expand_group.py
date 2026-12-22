"""Edit Group > Expand removes only the view group wrapper, unlike the visibility toggle."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6 import QtCore,QtWidgets
from UI.main.timeline_widget import GROUP_ROLE
import test_timeline_reference_ui as fixtures


class TimelineGroupExpandTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def layout(self):
        fixture=fixtures.TimelineReferenceTest()
        fixture.app=self.app
        owner,sketch,body=fixture.layout()
        self.addCleanup(fixture.doCleanups)
        owner.documents=SimpleNamespace(current=object())
        return owner,sketch,body

    @staticmethod
    def expand_action(menu):
        for action in menu.actions():
            if action.objectName()=='timelineExpandGroupWrapper':return action
            if (child:=action.menu()) is not None:
                found=TimelineGroupExpandTest.expand_action(child)
                if found is not None:return found
        return None

    def test_expanded_and_collapsed_context_menu_remove_only_wrapper(self):
        for collapsed in (False,True):
            with self.subTest(collapsed=collapsed):
                owner,sketch,body=self.layout()
                manager=owner.action_manager
                graph=manager.parametric_graph
                before=graph.to_data()
                original_marker=2
                group={'name':'Sketch and extrude','features':[sketch.id,body.id],'collapsed':collapsed}
                owner.timeline_groups=[group]
                owner.apply_timeline_groups()
                timeline=owner.timeline_widget
                timeline.set_marker_row(original_marker)
                self.assertEqual(timeline.item(3).isHidden(),collapsed)
                self.assertTrue(timeline.item(2).data(GROUP_ROLE))
                undo_count=len(manager.graph_undo)
                def choose(menu,position):
                    action=self.expand_action(menu)
                    self.assertIsNotNone(action)
                    self.assertEqual(action.text(),'Expand')
                    self.assertEqual(action.parent().title(),'Edit Group')
                    action.trigger()
                    return action
                with patch.object(owner,'execute_timeline_menu',side_effect=choose):
                    if collapsed:
                        owner.collapsed_timeline_group_menu(2,QtCore.QPoint())
                    else:
                        owner.parametric_context_menu(1,QtCore.QPoint())
                self.assertEqual(owner.timeline_groups,[])
                self.assertFalse(timeline.item(3).isHidden())
                self.assertFalse(timeline.item(2).data(GROUP_ROLE))
                self.assertEqual(timeline.marker_row,original_marker)
                self.assertIs(manager.parametric_graph,graph)
                self.assertEqual(graph.to_data(),before)
                self.assertEqual(len(manager.graph_undo),undo_count)
                self.assertEqual(group['features'],[sketch.id,body.id])

    def test_visibility_toggle_is_distinct_and_stale_group_menu_cannot_edit_new_document(self):
        owner,sketch,body=self.layout()
        graph=owner.action_manager.parametric_graph
        document=owner.documents.current
        group={'name':'Pair','features':[sketch.id,body.id],'collapsed':True}
        owner.timeline_groups=[group]
        owner.apply_timeline_groups()
        owner.toggle_timeline_group(group)
        self.assertIn(group,owner.timeline_groups)
        self.assertFalse(group['collapsed'])
        menu=QtWidgets.QMenu()
        self.addCleanup(menu.deleteLater)
        action=owner.add_timeline_group_edit_menu(menu,group)
        owner.documents.current=object()
        action.trigger()
        self.assertEqual(owner.timeline_groups,[group])
        owner.documents.current=document
        owner.timeline_preview=object()
        action.trigger()
        self.assertEqual(owner.timeline_groups,[group])
        owner.timeline_preview=None
        replacement=dict(group)
        owner.timeline_groups=[replacement]
        action.trigger()
        self.assertEqual(owner.timeline_groups,[replacement])
        self.assertIs(owner.timeline_groups[0],replacement)
        self.assertIs(owner.action_manager.parametric_graph,graph)

    def test_collapsed_group_menu_in_history_preview_has_no_wrapper_edit(self):
        owner,sketch,body=self.layout()
        owner.timeline_groups=[{'name':'Pair','features':[sketch.id,body.id],'collapsed':True}]
        owner.apply_timeline_groups()
        owner.timeline_preview=object()
        def choose(menu,position):
            self.assertIsNone(self.expand_action(menu))
            self.assertIn('Expand Group',[a.text() for a in menu.actions()])
            return None
        with patch.object(owner,'execute_timeline_menu',side_effect=choose):
            owner.collapsed_timeline_group_menu(2,QtCore.QPoint())
        self.assertEqual(len(owner.timeline_groups),1)
