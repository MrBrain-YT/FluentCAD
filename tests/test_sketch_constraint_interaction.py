"""Planar constraint gestures with real sketch actors, ribbon actions and Qt keys."""

import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

import numpy as np
from PySide6 import QtCore, QtTest, QtWidgets

import test_sketch_scene_constraints as viewport_fixture
from UI.main.content import LayoutManager
from UI.model.feature_graph import Feature, FeatureGraph


FIX = {'kind': 'fixed', 'entities': ['a'], 'value': [-6, -2]}
HORIZONTAL = {'kind': 'horizontal', 'entities': [['a', 'b']]}


class SketchConstraintInteractionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def scene(self, *constraints):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [-6, -2], 'b': [-2, 0], 'c': [2, 1], 'd': [6, 1]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}, {'type': 'line', 'points': ['c', 'd']}],
            'constraints': list(constraints),
        }, plane.id)
        self.sketch_id = sketch.id
        self.original = FeatureGraph([plane, sketch])
        self.manager, self.hover = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, self.original)
        self.messages = []
        self.manager.status_callback = self.messages.append
        owner = self.owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = self.manager
        owner.window = QtWidgets.QWidget()
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, owner.window)
        owner.plotter = QtWidgets.QWidget(owner.window)
        owner.plotter.setFocusPolicy(QtCore.Qt.StrongFocus)
        owner.command_actions, owner.tool_tabs_widgets = {}, {}
        owner.update_tool_state = Mock()
        owner.panel_inputs = SimpleNamespace(active_dialog=None, getItem=Mock(), exec_dialog=Mock())
        owner.shortcuts, owner.shortcut_registry = [], {}
        folder = Path(self.enterContext(TemporaryDirectory()))
        owner.settings = QtCore.QSettings(str(folder / 'settings.ini'), QtCore.QSettings.IniFormat)
        owner.register_constraint_delete_shortcut()
        return self.manager

    def ribbon(self):
        tab = self.owner.create_scetch_tab()
        self.addCleanup(viewport_fixture.dispose_viewport_test_widget, tab)
        return self.owner.command_actions

    def badge(self, index):
        center = self.manager.history_constraint_badges.bounds(index).center()
        self.manager.plotter.iren.interactor.SetEventPosition(round(center.x()), round(center.y()))
        self.manager._on_hover()

    def params(self):
        return self.manager.history_edit_graph.feature_step(self.sketch_id).parameters

    def test_badge_and_double_click_select_without_a_panel_and_delete_wins_over_curves(self):
        manager = self.scene(FIX, HORIZONTAL)
        self.badge(0)
        manager._on_click()
        self.assertEqual(manager.history_selection_items, [('constraint', 0)])
        self.assertIn('Delete', self.messages[-1])
        self.assertTrue(self.owner.inspect_sketch_constraint(1))
        self.assertEqual(manager.history_selection_items, [('constraint', 1)])
        self.owner.panel_inputs.exec_dialog.assert_not_called()
        self.assertFalse(self.owner.inspect_sketch_constraint(100))
        manager._apply_history_selection_hits([('segment', (0, 0))], extend=True)
        self.badge(0)
        before = self.original.results[self.sketch_id].constraint_status.points
        with patch.object(self.owner, 'delete_history_sketch_curve') as curve, \
                patch.object(QtWidgets.QMessageBox, 'question') as confirm:
            self.assertTrue(self.owner.delete_canvas_selection())
            curve.assert_not_called()
            confirm.assert_not_called()
        self.assertEqual(self.params()['constraints'], [FIX])
        self.assertEqual(self.params()['entities'], self.original.feature_step(self.sketch_id).parameters['entities'])
        after = manager.history_edit_graph.results[self.sketch_id].constraint_status.points
        for name, point in before.items():
            np.testing.assert_allclose(after[name], point, atol=1e-8)
        self.assertIsNone(manager.hover_target)
        self.assertFalse(manager.history_selection_items)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(self.params()['constraints'], [FIX, HORIZONTAL])

    def test_delete_after_toolbar_focus_ignores_text_fields_and_custom_binding(self):
        manager = self.scene(FIX, HORIZONTAL)
        manager.select_history_constraint(1)
        button = QtWidgets.QToolButton(self.owner.window)
        button.setFocusPolicy(QtCore.Qt.StrongFocus)
        field = QtWidgets.QLineEdit('123', self.owner.window)
        self.owner.window.show()
        self.owner.window.activateWindow()
        field.setFocus()
        self.app.processEvents()
        field.setCursorPosition(0)
        QtTest.QTest.keyClick(field, QtCore.Qt.Key_Delete)
        self.assertEqual(field.text(), '23')
        button.setFocus()
        self.app.processEvents()
        shortcut = self.owner.shortcuts[0]
        original_key = shortcut.key()
        shortcut.setKey('Alt+D')
        QtTest.QTest.keyClick(button, QtCore.Qt.Key_Delete)
        self.assertEqual(self.params()['constraints'], [FIX, HORIZONTAL])
        shortcut.setKey(original_key)
        QtTest.QTest.keyClick(button, QtCore.Qt.Key_Delete)
        self.assertEqual(self.params()['constraints'], [FIX])

    def test_removing_equal_radius_keeps_both_profiles_and_parametric_center(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'o': ['left', 0], 'p': [4, 0]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 1},
                         {'type': 'circle', 'center': 'p', 'radius': 3}],
            'constraints': [{'kind': 'equal_radius', 'entities': [['o', '@circle:0'], ['p', '@circle:1']]}],
        }, plane.id)
        original = FeatureGraph([plane, sketch], {'left': -4.})
        manager, _ = viewport_fixture.SketchSceneConstraintsTest.viewport(self, sketch, original)
        radii = original.results[sketch.id].constraint_status.radii
        self.assertAlmostEqual(radii['@circle:0'], radii['@circle:1'])
        self.assertTrue(manager.select_history_constraint(0))
        self.assertTrue(manager.delete_history_constraints())
        params = manager.history_edit_graph.feature_step(sketch.id).parameters
        self.assertEqual(params['points']['o'][0], 'left')
        self.assertFalse(params['constraints'])
        self.assertEqual(len(manager.history_edit_graph.results[sketch.id].profiles), 2)
        for i, circle in enumerate(params['entities']):
            self.assertAlmostEqual(circle['radius'], radii[f'@circle:{i}'])

    def test_clicking_a_selected_endpoint_again_clears_the_input_without_attaching_to_its_line(self):
        manager = self.scene()
        manager.start_sketch_constraint('coincident')
        self.hover(-6, -2)
        manager._on_click()
        self.assertEqual(len(manager.sketch_modifier.selected), 1)
        manager._on_click()
        self.assertFalse(manager.sketch_modifier.selected)
        self.assertFalse(self.params()['constraints'])

    def test_undo_after_two_picks_needs_no_escape_and_delete_is_reversible(self):
        manager = self.scene()
        manager.start_sketch_constraint('parallel')
        for point in ((4, 1), (-4, -1)):
            self.hover(*point)
            manager._on_click()
        self.assertEqual(self.params()['constraints'][0]['kind'], 'parallel')
        self.assertIsNotNone(manager.sketch_modifier)
        self.assertTrue(manager.undo_solid())
        self.assertIsNone(manager.sketch_modifier)
        self.assertFalse(self.params()['constraints'])
        self.assertTrue(manager.redo_solid())
        self.assertTrue(manager.select_history_constraint(0))
        self.assertTrue(manager.delete_history_constraints())
        self.assertFalse(self.params()['constraints'])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(self.params()['constraints'][0]['kind'], 'parallel')
        self.assertTrue(manager.redo_solid())
        self.assertFalse(self.params()['constraints'])

    def test_ribbon_applies_complete_pair_and_reversed_duplicate_allows_reselection(self):
        manager = self.scene()
        actions = self.ribbon()
        manager.set_history_selection([('entity', 0), ('entity', 1)])
        actions['constraint_parallel'].trigger()
        self.assertIsNone(manager.sketch_modifier)
        entry, = self.params()['constraints']
        self.assertEqual(entry['kind'], 'parallel')
        manager.set_history_selection([('entity', 1), ('entity', 0)], segments=[(1, 0), (0, 0)])
        actions['constraint_parallel'].trigger()
        self.assertIn('already exists', self.messages[-1])
        self.assertFalse(manager.sketch_modifier.selected)
        self.assertEqual(self.params()['constraints'], [entry])
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(self.params()['constraints'], [])

    def test_partial_selection_can_be_corrected_then_new_badge_can_be_deleted_directly(self):
        manager = self.scene()
        actions = self.ribbon()
        manager.set_history_selection([('entity', 0)])
        actions['constraint_parallel'].trigger()
        self.assertIn('1/2', self.messages[-1])
        self.hover(-4, -1)
        manager._on_click()
        self.assertFalse(manager.sketch_modifier.selected)
        self.hover(4, 1)
        manager._on_click()
        self.assertIn('1/2', self.messages[-1])
        self.hover(1, 5)
        manager._on_click()
        self.assertIn('No matching target', self.messages[-1])
        self.assertEqual(len(manager.sketch_modifier.selected), 1)
        self.hover(-4, -1)
        self.assertIsNotNone(manager.sketch_modifier.candidate)
        self.assertFalse(self.params()['constraints'])
        manager._on_click()
        self.assertEqual(self.params()['constraints'][0]['kind'], 'parallel')
        self.badge(0)
        manager._on_click()
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.history_selection_items, [('constraint', 0)])
        actions['constraint_remove'].trigger()
        self.owner.panel_inputs.getItem.assert_not_called()
        self.assertFalse(self.params()['constraints'])
        self.assertEqual(len(self.params()['entities']), 2)

    def test_wrong_preselection_can_be_replaced_with_points_in_the_same_command(self):
        manager = self.scene()
        actions = self.ribbon()
        self.owner.shell_language = SimpleNamespace(locale='Russian')
        manager.set_history_selection([('entity', 0), ('entity', 1)])
        actions['constraint_horizontal_vertical'].trigger()
        self.assertIn('Выделение не подходит', self.messages[-1])
        self.assertFalse(manager.history_selection_items)
        self.hover(-6, -2)
        manager._on_click()
        self.assertIn('1/2', self.messages[-1])
        self.hover(-2, 0)
        self.assertIn('Горизонтальность', self.messages[-1])
        manager._on_click()
        self.assertEqual(self.params()['constraints'], [HORIZONTAL])

    def test_preview_ignores_the_other_line_and_cannot_replace_a_newer_graph(self):
        from UI.model.sketch_drag import add_sketch_constraint

        manager = self.scene(FIX)
        manager.set_history_selection([('entity', 0)])
        manager.start_sketch_constraint('horizontal')
        session = manager.sketch_modifier
        self.assertIsNotNone(session.candidate)
        solution = session.preview[-2].GetMapper().GetInput()
        self.assertEqual(solution.GetNumberOfLines(), 1)
        current = add_sketch_constraint(self.original, self.sketch_id,
                                        {'kind': 'fixed', 'entities': ['d'], 'value': [6, 1]})
        manager.history_edit_graph = current
        self.assertFalse(session.apply())
        self.assertIs(manager.history_edit_graph, current)
        self.assertIsNone(manager.sketch_modifier)
        self.assertFalse(session.preview)

    def test_symmetry_prompt_distinguishes_axis_last_and_axis_first(self):
        manager = self.scene()
        manager.set_history_selection([('point', 'a'), ('point', 'b')])
        manager.start_sketch_constraint('symmetric')
        self.assertIn('2/3', self.messages[-1])
        self.assertIn('symmetry axis', self.messages[-1])
        manager.stop_sketch_modifier()
        manager.set_history_selection([('entity', 1), ('point', 'a')])
        manager.start_sketch_constraint('symmetric')
        self.assertIn('2/3', self.messages[-1])
        self.assertIn('point', self.messages[-1])
        self.assertNotIn('axis', self.messages[-1])

    def test_advanced_add_and_list_removal_share_draft_history_and_keep_solved_shape(self):
        manager = self.scene(FIX)
        actions = self.ribbon()
        prompt = self.owner.panel_inputs.getItem
        prompt.side_effect = [('Horizontal', True), ('a', True), ('b', True)]
        actions['constraint'].trigger()
        self.assertEqual(self.params()['constraints'], [FIX, HORIZONTAL])
        np.testing.assert_allclose(manager.history_edit_graph.results[self.sketch_id].constraint_status.points['b'],
                                   [-2, -2], atol=1e-7)

        def choose(_parent, _title, _label, choices, *args, on_current):
            on_current(choices[1])
            self.assertEqual(manager.hover_target, ('constraint', 1))
            return choices[1], True

        prompt.side_effect = choose
        actions['constraint_remove'].trigger()
        self.assertEqual(self.params()['constraints'], [FIX])
        np.testing.assert_allclose(self.params()['points']['b'], [-2, -2], atol=1e-7)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(self.params()['constraints'], [FIX, HORIZONTAL])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), self.original.to_data())
