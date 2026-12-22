"""Point context commands are tied to the graph used to build the menu."""
from unittest import TestCase
from unittest.mock import Mock

import numpy as np
from PySide6 import QtWidgets

from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


class SketchCoincidentContextTest(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [2, 0], 'c': [2, 0], 'd': [4, 0]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}, {'type': 'line', 'points': ['c', 'd']}],
            'constraints': [
                {'kind': 'coincident', 'entities': ['b', 'c']},
                {'kind': 'horizontal', 'entities': [['a', 'b']]},
            ],
        }, plane.id)
        self.graph = FeatureGraph([plane, sketch])
        self.sketch_id = sketch.id
        self.manager = ActionManager(None)
        self.manager.history_edit_graph = self.graph
        self.manager.history_edit_id = self.sketch_id
        self.manager.sketch_editing = True
        self.manager.render_history_sketch = Mock()
        self.manager.status_callback = Mock()
        self.owner = LayoutManager.__new__(LayoutManager)
        self.owner.action_manager = self.manager
        self.owner.start_sketch_move_command = Mock()

    def menu_for(self, *points):
        self.manager.history_selection_items = [('point', name) for name in points]
        menu = QtWidgets.QMenu()
        self.addCleanup(menu.deleteLater)
        self.owner.add_sketch_context_items(menu)
        return next((action for action in menu.actions() if action.text() == 'Delete Coincident'), None)

    def test_command_is_available_only_for_named_points_with_a_coincidence(self):
        self.assertIsNone(self.menu_for('d'))
        self.assertIsNotNone(self.menu_for('b'))
        self.assertIsNotNone(self.menu_for('c'))

    def test_two_selected_endpoints_remove_shared_relation_once_without_moving_geometry(self):
        action = self.menu_for('b', 'c')
        self.assertIsNotNone(action)
        action.trigger()
        updated = self.manager.history_edit_graph
        self.assertEqual([item['kind'] for item in updated.features[1].parameters['constraints']], ['horizontal'])
        for key, before in self.graph.results[self.sketch_id].constraint_status.points.items():
            np.testing.assert_allclose(updated.results[self.sketch_id].constraint_status.points[key], before)
        self.assertEqual(len(self.manager._constraint_changes), 1)
        self.assertTrue(self.manager.undo_solid())
        self.assertEqual(self.manager.history_edit_graph.to_data(), self.graph.to_data())

    def test_stale_menu_does_not_remove_constraints_after_graph_replacement(self):
        action = self.menu_for('b')
        replacement = FeatureGraph.from_data(self.graph.to_data())
        self.manager.history_edit_graph = replacement
        action.trigger()
        self.assertIs(self.manager.history_edit_graph, replacement)
        self.assertEqual(self.manager._constraint_changes, [])
        self.manager.render_history_sketch.assert_not_called()
        self.manager.status_callback.assert_called_once_with('The sketch changed. Select the points again.')
