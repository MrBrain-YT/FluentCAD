"""Native VTK component selection remains distinct from solid face/body picks."""
from dataclasses import replace
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

from UI.main.content import LayoutManager
from UI.main.model_browser import ModelBrowser
from UI.main.scene_context_menu import build_scene_context_menu, scene_alternatives
from UI.model.ActionManager import ActionManager
from UI.model.component_graph import new_component_parameters
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.measurement import measure_component
from UI.model.multi_view_scene import MultiViewScene
from UI.model.snapshot import load_snapshot, save_snapshot


class ComponentPriorityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.scene = pv.Plotter(off_screen=True)
        self.addCleanup(self.scene.close)
        self.manager = ActionManager(self.scene)
        self.browser = ModelBrowser()
        self.addCleanup(self.browser.close)

        features = []
        self.positions = (-18., -6., 6., 18.)
        for x in self.positions:
            features.append(Feature.create('Stock', 'primitive', {
                'type': 'box', 'dimensions': [4, 5, 4], 'position': [x, 0, 0],
            }, features[-1].id if features else None))
        base = FeatureGraph(features)
        source = base.latest_solid_id
        self.names = base.body_names[source]
        self.first = Feature.create('Assembly A', 'component_create', new_component_parameters('Assembly A'))
        self.second = Feature.create('Assembly B', 'component_create', new_component_parameters('Assembly B'))
        self.a = self.first.parameters['occurrence_id']
        self.b = self.second.parameters['occurrence_id']
        transfers = [Feature.create('Assign A', 'component_assign', {'body_ids': list(self.names[:2]),
                                                                    'destination': self.first.id}, source),
                     Feature.create('Assign B', 'component_assign', {'body_ids': [self.names[2]],
                                                                    'destination': self.second.id}, source)]
        self.graph = base.inserting(len(features), [self.first, self.second, *transfers])
        self.manager.install_parametric_graph(self.graph, reset_history=True)
        self.browser.refresh(self.manager)
        self.manager.timeline_callback = lambda: self.browser.refresh(self.manager)
        self.manager.scene_priority = 'component'
        camera = self.scene.camera
        camera.position, camera.focal_point, camera.up = (0, 0, 70), (0, 0, 0), (0, 1, 0)
        camera.parallel_projection = True
        camera.parallel_scale = 14
        self.scene.reset_camera_clipping_range()
        self.scene.show(auto_close=False)
        self.interactor = self.scene.iren.interactor

    def project(self, x, y=0, z=2):
        self.scene.renderer.SetWorldPoint(x, y, z, 1.)
        self.scene.renderer.WorldToDisplay()
        px, py = self.scene.renderer.GetDisplayPoint()[:2]
        return round(px), round(py)

    def click(self, body, *, ctrl=False, shift=False):
        self.interactor.SetEventPosition(*self.project(self.positions[body]))
        self.interactor.SetControlKey(ctrl)
        self.interactor.SetShiftKey(shift)
        try:
            self.manager._on_click()
        finally:
            self.interactor.SetControlKey(0)
            self.interactor.SetShiftKey(0)

    def faces_of(self, actor):
        return set(pv.wrap(actor.GetMapper().GetInput()).cell_data['face_id'].tolist())

    def keys(self):
        return self.manager.project_selection.keys()

    def test_visible_component_click_hover_modifiers_browser_and_unowned_behavior(self):
        mgr = self.manager
        expected_a = mgr.solid_body_face_ids(0) | mgr.solid_body_face_ids(1)
        self.interactor.SetEventPosition(*self.project(self.positions[0]))
        self.assertEqual(mgr._pick_scene_target(), ('component', self.a))
        mgr._on_hover()
        self.assertEqual(mgr.hover_target, ('component', self.a))
        self.assertEqual(self.faces_of(mgr.hover_actor), expected_a)
        self.click(0)
        self.assertEqual(self.keys(), {('component', self.a)})
        self.assertFalse(mgr.selected_face_ids)
        self.assertFalse(mgr.selected_edge_indices)
        self.assertEqual(self.faces_of(mgr.project_selection.component_actors[self.a]), expected_a)
        self.assertEqual(self.browser.selected_object_keys(), [('component', self.a)])
        self.assertIs(self.browser.selectedItems()[0], self.browser.groups['Components'].child(0))
        self.click(1, shift=True)
        self.assertEqual(self.keys(), {('component', self.a)})
        self.click(2, shift=True)
        self.assertEqual(self.keys(), {('component', self.a), ('component', self.b)})
        self.click(1, ctrl=True)
        self.assertEqual(self.keys(), {('component', self.b)})
        self.click(3, ctrl=True)
        self.assertEqual(self.keys(), {('component', self.b)})
        self.assertIsNone(mgr._pick_scene_target())
        self.assertTrue(mgr.cancel_pending_selection())
        self.assertFalse(self.keys())
        self.click(2)
        self.click(3)
        self.assertFalse(self.keys())
        self.assertFalse(mgr.selected_face_ids)
        mgr.scene_priority = 'body'
        self.click(3)
        self.assertEqual(self.keys(), {('body', 3)})

    def test_browser_pick_visibility_and_changed_ownership_remain_exact(self):
        self.browser.object_rows[('component', self.a)].setSelected(True)
        self.assertEqual(self.keys(), {('component', self.a)})
        self.browser.set_object_visibility({('body', 0): False})
        actors = self.manager.project_selection.component_actors
        self.assertEqual(self.faces_of(actors[self.a]), self.manager.solid_body_face_ids(1))
        self.interactor.SetEventPosition(*self.project(self.positions[0]))
        self.assertIsNone(self.manager._pick_scene_target())
        self.browser.set_object_visibility({('component', self.a): False})
        self.assertNotIn(self.a, actors)
        self.assertEqual(self.keys(), {('component', self.a)})
        self.browser.set_object_visibility({('component', self.a): True})
        self.assertEqual(self.faces_of(actors[self.a]), self.manager.solid_body_face_ids(1))
        self.browser.set_object_visibility({('body', 0): True})
        transfer = Feature.create('Move body to Assembly B', 'component_assign', {
            'body_ids': [self.names[0]], 'destination': self.second.id,
        }, self.graph.latest_solid_id)
        updated = self.graph.inserting(len(self.graph.features), [transfer])
        self.manager.install_parametric_graph(updated)
        self.assertEqual(self.keys(), {('component', self.a)})
        self.assertEqual(self.faces_of(actors[self.a]), self.manager.solid_body_face_ids(1))
        self.click(0)
        self.assertEqual(self.keys(), {('component', self.b)})
        self.assertEqual(self.faces_of(actors[self.b]),
                         self.manager.solid_body_face_ids(0) | self.manager.solid_body_face_ids(2))

    def test_area_paint_and_select_other_never_emit_topology_in_component_mode(self):
        mgr = self.manager
        mgr.selection_through = True
        p1, p2 = self.project(-21, -3), self.project(-15, 3)
        mgr.select_scene_rectangle(p1, p2, crossing=True)
        self.assertEqual(self.keys(), {('component', self.a)})
        self.assertFalse(mgr.selected_face_ids)
        # A window around only one member is insufficient unless crossing is on.
        mgr.select_scene_rectangle(p1, p2, crossing=False)
        self.assertFalse(self.keys())
        p = self.project(self.positions[2])
        root = self.project(self.positions[3])
        picked = mgr.pick_scene_paint_targets((p, root))
        self.assertEqual(tuple(picked), (('component', self.b),))
        mgr.preview_scene_paint_targets(picked)
        self.assertEqual(len(mgr.paint_preview_actors), 1)
        mgr.clear_scene_paint_preview()
        mgr.select_scene_paint_targets(picked)
        self.assertEqual(self.keys(), {('component', self.b)})
        self.assertFalse(mgr.selected_face_ids)
        self.interactor.SetEventPosition(*p)
        self.assertEqual(scene_alternatives(mgr, *p), [('Assembly B', ('component', self.b))])

    def test_ambiguous_body_lineage_does_not_guess_an_occurrence(self):
        source = self.graph.latest_solid_id
        names = self.graph.body_names[source]
        self.graph.body_names[source] = (names[0], names[0], names[2], names[3])
        self.manager.project_selection._component_cache = None
        self.interactor.SetEventPosition(*self.project(self.positions[0]))
        self.assertIsNone(self.manager._pick_scene_target())
        self.interactor.SetEventPosition(*self.project(self.positions[1]))
        self.assertIsNone(self.manager._pick_scene_target())
        self.interactor.SetEventPosition(*self.project(self.positions[2]))
        self.assertEqual(self.manager._pick_scene_target(), ('component', self.b))

    def test_component_body_folder_expansion_search_and_leaf_interactions(self):
        browser = self.browser
        a = ('component', self.a)
        row = browser.object_rows[a]
        folder = browser._component_body_folder(row)
        origin = browser._component_origin_folder(row)
        self.assertIsNotNone(origin)
        self.assertEqual({row.child(i) for i in range(row.childCount())}, {folder, origin})
        self.assertEqual(folder.text(0), 'Bodies')
        self.assertEqual([folder.child(i) for i in range(folder.childCount())],
                         [browser.object_rows[('body', 0)], browser.object_rows[('body', 1)]])
        self.assertIs(browser.object_rows[('body', 3)].parent(), browser.groups['Bodies'])
        self.assertFalse(folder.flags() & QtCore.Qt.ItemIsSelectable)
        self.assertIsNone(browser._object_menu(folder))

        browser.resize(400, 700)
        browser.show()
        browser.document.setExpanded(True)
        browser.groups['Components'].setExpanded(True)
        row.setExpanded(False)
        browser.setCurrentItem(row)
        browser.setFocus()
        self.app.processEvents()
        self.assertTrue(browser.visualItemRect(folder).isEmpty())
        QtTest.QTest.keyClick(browser, QtCore.Qt.Key_Right)
        self.assertFalse(browser.visualItemRect(folder.child(0)).isEmpty())
        QtTest.QTest.keyClick(browser, QtCore.Qt.Key_Left)
        self.assertTrue(browser.visualItemRect(folder).isEmpty())
        folder.setExpanded(False)
        browser.filter_objects('assembly a bodies body 2')
        self.assertTrue(row.isExpanded() and folder.isExpanded())
        self.assertTrue(folder.child(0).isHidden())
        self.assertFalse(folder.child(1).isHidden())
        browser.filter_objects('')
        self.assertFalse(row.isExpanded())
        self.assertFalse(folder.isExpanded())

        row.setExpanded(True)
        folder.setExpanded(True)
        body = folder.child(1)
        menu = browser._object_menu(body)
        next(action for action in menu.actions() if action.text() == 'Hide').trigger()
        self.assertEqual(browser.hidden_bodies, {1})
        browser.setCurrentItem(body)
        QtTest.QTest.keyClick(browser, QtCore.Qt.Key_Space)
        self.assertFalse(browser.hidden_bodies)
        self.assertEqual(browser.selected_object_keys(), [('body', 1)])
        self.assertTrue(self.manager.selected_face_ids or self.manager.project_selection.outlines)
        self.assertIn('Translate Component…', [action.text() for action in browser._component_placement_menu(row).actions()])

    def test_component_eye_gates_all_render_panes_and_round_trips_body_intent(self):
        browser, manager = self.browser, self.manager
        key = ('component', self.a)
        actor = manager.plotter.actors['main_part']
        unaffected = manager.solid_body_face_ids(2) | manager.solid_body_face_ids(3)
        self.browser.set_object_visibility({('body', 0): False})
        initial = unaffected | manager.solid_body_face_ids(1)
        self.assertEqual(self.faces_of(actor), initial)
        views = MultiViewScene(self.scene)
        self.addCleanup(views.close)
        views.set_layout('quad')

        def faces_all(expected):
            views.sync()
            self.assertEqual(self.faces_of(actor), expected)
            self.assertEqual(len(views.secondary), 3)
            for pane in views.secondary.values():
                self.assertEqual(self.faces_of(pane.mirror.actor('main_part')), expected)

        browser.resize(400, 670)
        browser.show()
        browser.document.setExpanded(True)
        browser.groups['Components'].setExpanded(True)
        browser.scrollToItem(browser.object_rows[key])
        self.app.processEvents()
        eye = browser.eye_rect(browser.indexFromItem(browser.object_rows[key]))
        self.assertFalse(eye.isEmpty())
        QtTest.QTest.mouseClick(browser.viewport(), QtCore.Qt.LeftButton, pos=eye.center())
        self.assertEqual(browser.hidden_bodies, {0, 1})
        self.assertEqual(browser.object_rows[('body', 1)].checkState(0), QtCore.Qt.Checked)
        self.assertEqual(browser.object_rows[('component', self.b)].checkState(0), QtCore.Qt.Checked)
        self.assertIs(manager.parametric_graph, self.graph)
        self.assertFalse(manager.graph_undo)  # Same display-only behavior as body eye.
        faces_all(unaffected)

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'assembly.fcad'
            save_snapshot(path, manager.current_part, [], [], feature_graph=manager.parametric_graph,
                          visibility=browser.export_visibility())
            _, _, _, restored, state = load_snapshot(path, include_feature_graph=True, include_visibility=True)
        self.assertEqual(state['hidden_components'], [self.a])
        self.assertEqual(state['hidden_body_ids'], [self.names[0]])
        browser.reset_visibility()
        manager.install_parametric_graph(restored, reset_history=True)
        actor = manager.plotter.actors['main_part']
        browser.restore_visibility(manager, state)
        faces_all(unaffected)
        browser.set_object_visibility({key: True})
        faces_all(initial)
        self.assertEqual(browser.hidden_bodies, {0})

    def test_canvas_v_keeps_non_topology_occurrence_to_show_again(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.action_manager = self.manager
        owner.panel_inputs = Mock(active_dialog=None)
        owner.documents = Mock()
        owner.model_browser = self.browser
        owner.shortcuts, owner.shortcut_registry, owner.settings = [], {}, Mock()
        owner.settings.value.side_effect = lambda _, default, **kwargs: default
        center = owner.plotter = QtWidgets.QWidget()
        center.setFocusPolicy(QtCore.Qt.StrongFocus)
        owner.window.setCentralWidget(center)
        owner.register_visibility_shortcut()
        owner.window.show()
        owner.window.activateWindow()
        center.setFocus()
        self.app.processEvents()
        self.click(0)
        key = ('component', self.a)
        self.assertEqual(self.keys(), {key})
        QtTest.QTest.keyClick(center, QtCore.Qt.Key_V)
        self.assertEqual(self.browser.hidden_bodies, {0, 1})
        self.assertEqual(self.keys(), {key})
        self.assertEqual(self.browser.selected_object_keys(), [key])
        self.assertFalse(self.manager.project_selection.component_actors)
        QtTest.QTest.keyClick(center, QtCore.Qt.Key_V)
        self.assertFalse(self.browser.hidden_bodies)
        self.assertFalse(self.manager.selected_face_ids)
        self.assertIn(self.a, self.manager.project_selection.component_actors)

    def test_hidden_occurrence_follows_live_ownership_not_old_body_indices(self):
        manager, browser = self.manager, self.browser
        browser.set_object_visibility({('component', self.a): False})
        transferred = Feature.create('Transfer to visible component', 'component_assign', {
            'body_ids': [self.names[0]], 'destination': self.second.id,
        }, self.graph.latest_solid_id)
        updated = self.graph.inserting(len(self.graph.features), [transferred])
        manager.install_parametric_graph(updated)
        self.assertEqual(browser.hidden_bodies, {1})
        self.click(0)
        self.assertEqual(self.keys(), {('component', self.b)})
        manager.undo_solid()
        self.assertEqual(browser.hidden_bodies, {0, 1})
        self.assertEqual(browser.hidden_components, {self.a})

    def test_component_gate_does_not_hide_bodies_with_ambiguous_lineage(self):
        source = self.graph.latest_solid_id
        self.graph.body_names[source] = (self.names[0], self.names[0], *self.names[2:])
        self.manager.project_selection._component_cache = None
        self.browser.refresh(self.manager)
        self.browser.set_object_visibility({('component', self.a): False})
        self.assertFalse(self.browser.hidden_bodies)
        actor = self.manager.plotter.actors['main_part']
        self.assertTrue(self.manager.solid_body_face_ids(0) <= self.faces_of(actor))
        self.assertTrue(self.manager.solid_body_face_ids(1) <= self.faces_of(actor))

    def test_component_properties_sum_overlapping_solids_only_and_require_every_density(self):
        manager = self.manager
        a, b, *tail = self.graph.features
        b = replace(b, parameters={**b.parameters, 'position': [-16, 0, 0]})
        graph = FeatureGraph([a, b, *tail])
        manager.install_parametric_graph(graph)
        solid_a, solid_b = graph.latest_solid.solids()[:2]
        self.assertGreater((solid_a & solid_b).volume, 0)
        data = measure_component(manager, self.a)
        self.assertEqual(data['count'], 2)
        self.assertAlmostEqual(data['volume'], 160.)
        self.assertIsNone(data['mass'])
        self.assertIsNone(data['center_of_mass'])
        self.assertAlmostEqual(data['area'], sum(f.area for solid in (solid_a, solid_b) for f in solid.faces()))
        graph = graph.edit_body_material([0], {'name': 'Light', 'density_kg_m3': 1000})
        manager.install_parametric_graph(graph)
        self.assertIsNone(measure_component(manager, self.a)['mass'])
        graph = graph.edit_body_material([1], {'name': 'Dense', 'density_kg_m3': 2500})
        manager.install_parametric_graph(graph)
        physical = measure_component(manager, self.a)
        self.assertAlmostEqual(physical['mass'], 0.00028)
        a_center, b_center = solid_a.center(), solid_b.center()
        self.assertAlmostEqual(physical['center_of_mass'][0], (a_center.X + 2.5 * b_center.X) / 3.5)
        self.assertAlmostEqual(measure_component(manager, self.b)['volume'], 80.)

    def test_component_properties_reject_ambiguous_ownership_and_label_empty(self):
        manager = self.manager
        names = self.graph.body_names[self.graph.latest_solid_id]
        self.graph.body_names[self.graph.latest_solid_id] = (names[0], names[0], *names[2:])
        with self.assertRaisesRegex(ValueError, 'ownership is ambiguous'):
            measure_component(manager, self.a)
        with self.assertRaisesRegex(ValueError, 'occurrence is unavailable'):
            measure_component(manager, 'missing')
        empty = Feature.create('Empty component', 'component_create', new_component_parameters('Empty component'))
        graph = FeatureGraph([*self.graph.features, empty])
        manager.install_parametric_graph(graph)
        self.assertEqual(measure_component(manager, empty.parameters['occurrence_id']),
                         {'name': 'Empty component', 'count': 0, 'volume': 0., 'area': 0.,
                          'mass': None, 'center_of_mass': None})

    def test_component_properties_browser_hidden_and_viewport_native_menus(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.action_manager = self.manager
        owner.model_browser = browser = self.browser
        owner.panel_inputs = Mock(active_dialog=None)
        owner.report_status = Mock()
        browser.command_requested.connect(owner.run_browser_command)
        owner.plotter = QtWidgets.QWidget(owner.window)
        owner.plotter.iren = self.scene.iren
        owner.scene_selection = Mock()
        owner.scene_selection._display_point.return_value = self.project(self.positions[0])
        owner.scene_context_commands = {}
        owner.command_actions = {'fit': Mock()}
        owner.repeatable_command = Mock(return_value=None)
        owner.set_navigation_mode = Mock()
        owner.show_command_search = Mock()

        def run_and_read(action):
            dialogs = []
            def read():
                from UI.main.component_properties import ComponentPropertiesDialog

                popup = self.app.activeModalWidget()
                if isinstance(popup, ComponentPropertiesDialog):
                    details = '\n'.join(label.text() for label in popup.findChildren(QtWidgets.QLabel))
                    dialogs.append((popup.windowTitle(), details))
                    popup.reject()
            QtCore.QTimer.singleShot(40, read)
            action.trigger()
            self.assertEqual(len(dialogs), 1)
            title, body = dialogs[0]
            self.assertEqual(title, 'Component Properties')
            self.assertIn('Assembly A', body)
            self.assertIn('Solid bodies: 2', body)
            self.assertIn('Total solid volume: 160.0000 mm³', body)
            self.assertIn('overlaps are counted for each body', body)
            self.assertIn('every body has a physical material', body)

        key = ('component', self.a)
        browser.set_object_visibility({key: False})
        self.assertEqual(browser.hidden_bodies, {0, 1})
        menu = browser._component_placement_menu(browser.object_rows[key])
        self.assertTrue(menu is not None)
        run_and_read(next(action for action in menu.actions() if action.text() == 'Component Properties'))
        self.assertEqual(browser.hidden_bodies, {0, 1})
        browser.set_object_visibility({key: True})
        menu = build_scene_context_menu(owner, QtCore.QPoint()).context
        self.assertEqual(self.keys(), {key})
        run_and_read(next(action for action in menu.actions() if action.text() == 'Component Properties'))
        self.assertIs(self.manager.parametric_graph, self.graph)
        self.assertFalse(self.manager.graph_undo)
        owner.report_status.assert_not_called()

    def test_filters_dialog_can_select_and_save_component_priority(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.window = QtWidgets.QMainWindow()
        self.addCleanup(owner.window.close)
        owner.action_manager = self.manager
        owner.settings = Mock()
        owner.preferences = {}
        owner.panel_inputs = Mock()

        def choose(dialog):
            priority = next(box for box in dialog.findChildren(QtWidgets.QComboBox)
                            if box.accessibleName() == 'Selection priority')
            self.assertIn('unassigned', priority.itemData(priority.findData('component'), QtCore.Qt.ToolTipRole))
            priority.setCurrentIndex(priority.findData('component'))
            return QtWidgets.QDialog.Accepted

        self.manager.scene_priority = 'auto'
        owner.panel_inputs.exec_dialog.side_effect = choose
        owner.edit_selection_filters()
        self.assertEqual(self.manager.scene_priority, 'component')
        owner.settings.setValue.assert_any_call('selection/priority', 'component')
