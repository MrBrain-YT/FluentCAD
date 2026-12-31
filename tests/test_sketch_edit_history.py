"""Transactions inside a planar sketch must not leak into document Undo."""
import unittest

import numpy as np
import pyvista as pv
from PySide6.QtWidgets import QApplication

from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager


class SketchEditHistoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        owner = LayoutManager.__new__(LayoutManager)
        self.m = m = owner.action_manager = ActionManager(pv.Plotter(off_screen=True))
        self.addCleanup(m.plotter.close)
        owner.update_tool_state = lambda: None
        m.stop_drawing_for_history = lambda: owner.disable_active_tool(cancel_drawing=True)
        m.snap_to_grid = m.snap_to_points = False
        m._start_sketch((0., 0., 1.), (0., 0., 0.), x_dir=(1., 0., 0.))

    def place(self, *points):
        for x, y in points:
            self.m.active_tool.place_sketch_point(np.array([float(x), float(y), 0.]))

    def rectangle(self):
        self.m.activate_straight_shape('rectangle')
        self.place((0, 0), (30, 14))

    def draft(self):
        return self.m.history_edit_graph.feature_step(self.m.history_edit_id).parameters

    def test_polyline_segments_and_closed_figures_are_separate_and_replayable(self):
        m = self.m
        self.rectangle()
        m.activate_circle_mode()
        self.place((7, 6), (9, 6))
        m.activate_line_mode()
        self.place((32, 17), (33, 19), (35, 19), (40, 22))
        for entity_count, line_vertices in [(3, 3), (3, 2), (2, None), (1, None), (0, None)]:
            self.assertTrue(m.undo_solid())
            entities = self.draft()['entities']
            self.assertEqual(len(entities), entity_count)
            if line_vertices:
                self.assertEqual(len(entities[-1]['points']), line_vertices)
        self.assertFalse(m.undo_solid())
        for _ in range(5):
            self.assertTrue(m.redo_solid())
        self.assertFalse(m.redo_solid())
        self.assertEqual(len(self.draft()['entities'][-1]['points']), 4)
        self.assertTrue(m.sketch_editing)
        self.assertFalse(m.graph_undo or m.graph_redo)

    def test_branch_from_restored_state_drops_redo_and_cancel_clears_session(self):
        m = self.m
        self.rectangle()
        m.activate_circle_mode()
        self.place((7, 6), (9, 6))
        self.assertTrue(m.undo_solid())
        rectangle = m.history_edit_graph.to_data()
        m.activate_line_mode()
        self.place((50, 0), (50, 6))
        self.assertFalse(m.redo_solid())
        self.assertEqual(len(self.draft()['entities']), 2)
        self.assertTrue(m.undo_solid())
        self.assertEqual(m.history_edit_graph.to_data(), rectangle)
        m.cancel_history_sketch()
        self.assertFalse(m._constraint_changes or m._constraint_redos)
        self.assertIsNone(m.parametric_graph)

    def test_moving_a_point_preserves_the_original_step(self):
        m = self.m
        m.activate_line_mode()
        self.place((1, 2), (6, 8))
        self.assertTrue(m.undo_solid())
        self.assertTrue(m.redo_solid())
        before = m.history_edit_graph.to_data()
        name = self.draft()['entities'][0]['points'][0]
        m.move_history_point(name, (2., 4.))
        after = m.history_edit_graph.to_data()
        self.assertNotEqual(before, after)
        self.assertTrue(m.undo_solid())
        self.assertEqual(m.history_edit_graph.to_data(), before)
        self.assertTrue(m.redo_solid())
        self.assertEqual(m.history_edit_graph.to_data(), after)
        self.assertTrue(m.undo_solid())
        self.assertTrue(m.undo_solid())
        self.assertFalse(self.draft()['entities'])
