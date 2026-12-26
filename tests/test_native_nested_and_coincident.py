"""Actual viewport and tree gestures for occurrence identity and hidden coincidences."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import numpy as np
from PySide6 import QtCore, QtTest

import test_native_sketch_dimension_edit as native_fixture
from test_nested_component_rigid_group import nested_fixture
from UI.model.component_graph import component_occurrence_projection
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.snapshot import load_snapshot, save_snapshot
from UI.main.sketch_precision_editor import viewport_position


class NativeTreeAndCoincidenceTest(TestCase):
    def fixture(self):
        session=native_fixture.NativeSketchDimensionTest()
        self.addCleanup(session.doCleanups)
        session.setUp()
        session.finish_test()
        return session

    def test_native_tree_click_selects_leaf_occurrence_and_body_differently_after_expansion(self):
        fixture=self.fixture()
        graph,_,_,_,parent,child,leaf,_=nested_fixture()
        manager,view=fixture.manager,fixture.view
        manager.install_parametric_graph(graph,reset_history=True)
        browser=view.model_browser
        records,_,_=component_occurrence_projection(graph)
        sub=records[child].occurrence.identity
        payload=records[leaf].occurrence.identity
        hierarchy=tuple(browser.object_rows[('component',key)] for key in (parent,sub,payload))
        self.assertIs(hierarchy[2].parent(),hierarchy[1])
        self.assertIs(hierarchy[1].parent(),hierarchy[0])
        body=browser.object_rows[('body',2)]
        ancestors=[]
        for row in (hierarchy[0],hierarchy[1],hierarchy[2],body):
            item=row.parent()
            while item is not None:
                ancestors.append(item)
                item=item.parent()
        for row in reversed(ancestors):
            row.setExpanded(True)
        fixture.app.processEvents()
        baseline=graph.to_data()
        for key in (('component',parent),('component',sub),('component',payload),('body',2),('component',payload)):
            with self.subTest(key=key):
                row=browser.object_rows[key]
                browser.scrollToItem(row)
                fixture.app.processEvents()
                rect=browser.visualItemRect(row)
                point=QtCore.QPoint(min(rect.right()-5,rect.left()+105),rect.center().y())
                self.assertTrue(browser.viewport().rect().contains(point),(key,rect))
                self.assertIs(browser.itemAt(point),row)
                self.assertIs(fixture.app.widgetAt(browser.viewport().mapToGlobal(point)),browser.viewport())
                QtTest.QTest.mouseClick(browser.viewport(),QtCore.Qt.LeftButton,pos=point)
                fixture.app.processEvents()
                self.assertEqual(browser.selected_object_keys(),[key])
                self.assertEqual(manager.project_selection.keys(),{key})
                if key[0]=='component':
                    self.assertEqual(browser.selected_move_occurrences(),(key[1],))
                    self.assertFalse(manager.selected_face_ids)
                else:
                    self.assertIsNone(browser.selected_move_occurrences())
                    self.assertEqual(manager.selected_face_ids,manager.solid_body_face_ids(2))
                    self.assertFalse(manager.project_selection.component_actors)
        self.assertEqual(manager.parametric_graph.to_data(),baseline)
        self.assertFalse(manager.graph_undo)

    def test_native_hidden_coincidence_is_removed_from_the_point_menu_and_undoes(self):
        fixture=self.fixture()
        manager,view=fixture.manager,fixture.view
        plane=Feature.create('Support','datum_plane',{})
        sketch=Feature.create('Two segments, one coincidence','planar_sketch',{
            'points':{'a':[-4.,0.],'b':[0.,0.],'c':[0.,0.],'d':[3.,2.]},
            'entities':[{'type':'line','points':['a','b']},{'type':'line','points':['c','d']}],
            'constraints':[{'kind':'coincident','entities':['b','c']},
                           {'kind':'horizontal','entities':[['a','b']]}],
        },plane.id)
        graph=FeatureGraph([plane,sketch])
        fixture.load_sketch(graph,sketch)
        manager.set_sketch_display('constraints',False)
        original=manager.history_edit_graph.to_data()
        before=manager.history_edit_graph.results[sketch.id].constraint_status.points
        point=QtCore.QPoint(*map(round,viewport_position(fixture.plotter,(0.,0.,0.))))
        self.assertTrue(fixture.plotter.rect().contains(point))
        fixture.move_mouse(point)
        QtTest.QTest.mouseClick(fixture.plotter,QtCore.Qt.RightButton,pos=point)
        fixture.app.processEvents()
        popup=view.marking_gesture.popup
        self.assertIsNotNone(popup)
        self.assertTrue(popup.isVisible())
        self.assertIn(manager.history_selection_items,[ [('point','b')], [('point','c')] ])
        action=next((action for action in popup.commands.context.actions()
                     if action.text()=='Удалить совпадение'),None)
        self.assertIsNotNone(action,[item.text() for item in popup.commands.context.actions()])
        self.assertTrue(action.isEnabled())
        action.trigger()
        fixture.app.processEvents()
        changed=manager.history_edit_graph
        self.assertEqual([x['kind'] for x in changed.feature_step(sketch.id).parameters['constraints']],['horizontal'])
        for key,local in before.items():
            np.testing.assert_allclose(changed.results[sketch.id].constraint_status.points[key],local,atol=1.e-9)
        self.assertEqual(len(manager._constraint_changes),1)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),original)
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(),changed.to_data())
        with TemporaryDirectory() as work:
            snapshot=Path(work,'Удалено совпадение.fcad')
            save_snapshot(snapshot,None,[],[],feature_graph=changed)
            opened=load_snapshot(snapshot,include_feature_graph=True)[-1]
        self.assertEqual(opened.to_data(),changed.to_data())
