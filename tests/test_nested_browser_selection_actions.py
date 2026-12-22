"""Exact occurrence versus direct body selection under a nested Browser tree."""
import unittest
from unittest.mock import patch

import pyvista as pv
from PySide6 import QtCore,QtWidgets

from UI.main.model_browser import ModelBrowser
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import component_occurrence_projection
from UI.model.feature_graph import Feature
from test_nested_component_rigid_group import nested_fixture,roots


class NestedBrowserSelectionActionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        plotter=pv.Plotter(off_screen=True,window_size=(560,440))
        self.addCleanup(plotter.close)
        plotter.suppress_rendering=True
        self.manager=ActionManager(plotter)
        self.browser=ModelBrowser()
        self.addCleanup(self.browser.close)
        self.graph,_,_,father,self.parent,child,leaf,payload=nested_fixture()
        self.child=self.graph.results[child].occurrence.identity
        self.leaf=self.graph.results[leaf].occurrence.identity
        self.payload_index=self.graph.body_names[self.graph.latest_solid_id].index(payload)
        self.manager.install_parametric_graph(self.graph,reset_history=True)
        self.browser.refresh(self.manager)
        self.manager.timeline_callback=lambda:self.browser.refresh(self.manager)

    def menu_action(self,key,label):
        row=self.browser.object_rows[key]
        menu=self.browser._component_placement_menu(row) if key[0]=='component' else self.browser._object_menu(row)
        self.addCleanup(menu.deleteLater)
        return next(action for action in menu.actions() if action.text()==label)

    def assert_selection(self,keys):
        self.assertEqual(self.manager.project_selection.keys(),set(keys))
        self.assertEqual(set(self.browser.selected_object_keys()),set(keys))
        self.assertIs(self.manager.parametric_graph,self.graph)
        self.assertFalse(self.manager.graph_undo)

    def test_select_owner_then_parent_then_direct_bodies(self):
        bkey=('body',self.payload_index)
        self.browser.setCurrentItem(self.browser.object_rows[bkey],0,QtCore.QItemSelectionModel.ClearAndSelect)
        self.assert_selection([bkey])
        self.assertIsNone(self.browser.selected_move_occurrences())
        self.menu_action(bkey,'Select Owning Component').trigger()
        self.assert_selection([('component',self.leaf)])
        self.assertFalse(self.manager.selected_face_ids)
        self.assertEqual(self.browser.selected_move_occurrences(),(self.leaf,))
        self.menu_action(('component',self.leaf),'Select Parent Component').trigger()
        self.assert_selection([('component',self.child)])
        self.assertFalse(self.manager.selected_face_ids)
        self.assertFalse(any(action.text()=='Select Direct Component Bodies'
            for action in self.browser._component_placement_menu(self.browser.object_rows[('component',self.child)]).actions()))
        self.menu_action(('component',self.child),'Select Parent Component').trigger()
        self.assert_selection([('component',self.parent)])
        direct=self.manager.project_selection.component_index()[1][self.parent]
        self.assertNotIn(self.payload_index,direct)
        self.menu_action(('component',self.parent),'Select Direct Component Bodies').trigger()
        self.assert_selection([('body',i) for i in direct])
        self.assertIsNone(self.browser.selected_move_occurrences())
        self.assertFalse(self.manager.project_selection.components)

    def test_leaf_direct_body_command_keeps_body_intent_despite_component_priority(self):
        self.manager.scene_priority='component'
        row=self.browser.object_rows[('component',self.leaf)]
        row.parent().setExpanded(False)
        self.menu_action(('component',self.leaf),'Select Direct Component Bodies').trigger()
        self.assert_selection([('body',self.payload_index)])
        self.assertTrue(row.parent().isExpanded())
        self.assertTrue(row.isExpanded())
        self.assertEqual(self.manager.selected_face_ids,self.manager.solid_body_face_ids(self.payload_index))
        self.assertFalse(self.manager.project_selection.component_actors)
        self.manager.clear_scene_selection(render=False)
        self.assertFalse(self.manager.project_selection.keys())

    def test_explicit_browser_body_not_inferred_again_from_shared_face_membership(self):
        index=self.payload_index
        actual_faces=self.manager.solid_body_face_ids(index)
        face=next(iter(actual_faces))
        self.manager.project_selection.select([('body',index)])
        self.assertEqual(self.manager.project_selection.keys(),{('body',index)})
        # Verify the witness is used before the legacy geometric inference.
        # This is important even when source topology contains shared faces.
        with patch.object(self.manager,'_cache_body_topology',side_effect=AssertionError('unexpected inference')):
            self.assertEqual(self.manager.project_selection.keys(),{('body',index)})
        self.manager.selected_face_ids.discard(face)
        self.assertIsNone(self.manager.project_selection._explicit_body_keys())
        self.manager.clear_body_selection(render=False)
        self.assertFalse(self.manager.project_selection.keys())

    def test_stale_menu_does_not_select_same_ordinal_on_new_graph(self):
        action=self.menu_action(('component',self.leaf),'Select Direct Component Bodies')
        other,_=roots(self.graph)['Moving B']
        payload=self.graph.body_names[self.graph.latest_solid_id][self.payload_index]
        transfer=Feature.create('Assign elsewhere','component_assign',
                                {'body_ids':[payload],'destination':other},self.graph.latest_solid_id)
        changed=self.graph.inserting(len(self.graph.features),[transfer])
        self.manager.install_parametric_graph(changed)
        self.manager.clear_scene_selection(render=False)
        self.browser.sync_scene_selection()
        action.trigger()
        self.assertFalse(self.manager.project_selection.keys())
        self.assertFalse(self.browser.selected_object_keys())
        body=self.menu_action(('body',self.payload_index),'Select Owning Component')
        body.trigger()
        expected=changed.results[other].occurrence.identity
        self.assertEqual(self.manager.project_selection.keys(),{('component',expected)})
