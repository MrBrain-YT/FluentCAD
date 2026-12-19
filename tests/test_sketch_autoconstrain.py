"""Reviewed axis suggestions prove solver rank and remain non-destructive until UI Apply."""
import os
from pathlib import Path
import sys
import unittest

import numpy as np
import pyvista as pv
from PySide6 import QtCore, QtTest, QtWidgets

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_autoconstrain import angular_suggestions, axis_suggestions, solve_suggestions


class AutoConstrainTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def fixture(self, *, blocked=True):
        plane = Feature.create('Plane', 'datum_plane', {})
        points = {'a': [0, 0], 'b': [6, .18], 'c': [12, 0], 'd': [12.12, 5],
                  'e': [15, 0], 'f': [20, .1], 'g': [2, 7], 'h': [4, 9]}
        entities = [{'type': 'line', 'points': pair} for pair in
                    (['a', 'b'], ['c', 'd'], ['e', 'f'], ['g', 'h'])]
        restrictions = ([{'kind': 'fixed', 'entities': [name], 'value': points[name]} for name in ('e', 'f')]
                        if blocked else [])
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': points, 'entities': entities, 'constraints': restrictions,
        }, plane.id)
        return FeatureGraph([plane, sketch]), sketch.id

    def viewport(self, graph, sketch):
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch, draft_graph=graph)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 18
        plotter.show(auto_close=False)
        owner = LayoutManager.__new__(LayoutManager)
        owner.action_manager = manager
        owner.report_status = manager.status_callback
        owner.update_tool_state = lambda: None
        self.panels = []

        def show(panel):
            self.panels.append(panel)
            panel.session = manager.sketch_modifier
            panel.show()
            self.addCleanup(panel.close)

        owner.show_sketch_modifier_panel = show
        return owner, manager

    def test_rank_dedup_and_skip_conflicting_or_existing_relations(self):
        graph, sketch = self.fixture()
        original = graph.to_data()
        state = graph.results[sketch].constraint_status
        proposed = axis_suggestions(state, [('b', 'a'), ('a', 'b'), ('c', 'd'), ('e', 'f'), ('g', 'h')])
        self.assertEqual([item.names for item in proposed], [('e', 'f'), ('c', 'd'), ('a', 'b')])
        candidate, accepted = solve_suggestions(graph, sketch, proposed)
        self.assertEqual([item.kind for item in accepted], ['vertical', 'horizontal'])
        after = candidate.results[sketch].constraint_status
        self.assertEqual(after.degrees_of_freedom, state.degrees_of_freedom - 2)
        self.assertAlmostEqual(after.points['a'][1], after.points['b'][1])
        self.assertAlmostEqual(after.points['c'][0], after.points['d'][0])
        for name in ('e', 'f', 'g', 'h'):
            np.testing.assert_array_equal(after.points[name], state.points[name])
        unchanged, new = solve_suggestions(candidate, sketch, proposed)
        self.assertEqual(new, ())
        self.assertIs(unchanged, candidate)
        self.assertEqual(graph.to_data(), original)

    def test_oblique_pairs_suggest_only_relations_that_reduce_rank(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        segments = [('a', 'b'), ('c', 'd'), ('e', 'f'), ('g', 'h')]
        points = {'a': [0, 0], 'b': [10, 10], 'c': [0, 3], 'd': [10, 13],
                  'e': [20, 0], 'f': [10, 10], 'g': [22, 3], 'h': [27, 10]}
        sketch = Feature.create('Oblique', 'planar_sketch', {
            'points': points, 'entities': [{'type': 'line', 'points': list(pair)} for pair in segments],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        state = graph.results[sketch.id].constraint_status
        proposed = angular_suggestions(state, [*segments, ('b', 'a')])
        self.assertEqual(len(proposed), 3)
        self.assertEqual({item.kind for item in proposed}, {'parallel', 'perpendicular'})
        self.assertTrue(all(all(not {'g', 'h'}.intersection(group) for group in item.groups) for item in proposed))
        candidate, applied = solve_suggestions(graph, sketch.id, proposed)
        self.assertEqual(len(applied), 2)
        after = candidate.results[sketch.id].constraint_status
        self.assertEqual(after.degrees_of_freedom, state.degrees_of_freedom - 2)
        for name in ('g', 'h'):
            np.testing.assert_array_equal(after.points[name], state.points[name])
        self.assertFalse(graph.features[-1].parameters.get('constraints'))

    def test_native_review_selects_subset_preview_is_not_commit_and_undo_is_single(self):
        graph, sketch = self.fixture()
        owner, manager = self.viewport(graph, sketch)
        manager.set_history_selection([('entity', i) for i in range(4)])
        self.assertTrue(owner.start_sketch_autoconstrain())
        session = manager.sketch_modifier
        panel = self.panels[-1]
        self.assertEqual(len(session.preview), 2)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertFalse(session.apply())
        horizontal = next(box for box in panel.findChildren(QtWidgets.QCheckBox) if box.text().startswith('Horizontal'))
        horizontal.setChecked(False)
        self.assertEqual([item.kind for item in session.accepted], ['vertical'])
        self.assertEqual(len(session.preview), 1)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        QtTest.QTest.mouseClick(panel.apply_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        applied = manager.history_edit_graph.features[-1].parameters['constraints']
        self.assertEqual([item['kind'] for item in applied], ['fixed', 'fixed', 'vertical'])
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())

    def test_cancel_and_unselected_segments_remain_unchanged(self):
        graph, sketch = self.fixture()
        owner, manager = self.viewport(graph, sketch)
        self.assertFalse(owner.start_sketch_autoconstrain())
        manager.set_history_selection([('entity', 0)])
        self.assertTrue(owner.start_sketch_autoconstrain())
        panel = self.panels[-1]
        self.assertEqual([item.names for item in manager.sketch_modifier.suggestions], [('a', 'b')])
        QtTest.QTest.mouseClick(panel.done_button, QtCore.Qt.LeftButton)
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertEqual(manager._constraint_changes, [])


if __name__ == '__main__':
    unittest.main()
