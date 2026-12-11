"""Nonmodal live polygon side count changes the tool before committing."""
import unittest

import numpy as np
import pyvista as pv
from PySide6 import QtWidgets

from UI.main.sketch_polygon_sides import SketchPolygonSides
from UI.model.ActionManager import ActionManager
from UI.model.tools.StraightShape import POLYGON_KINDS


class PolygonSidesOverlayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_all_polygon_modes_change_exact_preview_in_place_and_commit_the_new_count(self):
        for kind in POLYGON_KINDS:
            with self.subTest(kind=kind):
                plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
                self.addCleanup(plotter.close)
                manager = ActionManager(plotter)
                manager.snap_to_grid = manager.snap_to_points = False
                manager._start_sketch(np.array([0., 0., 1.]), np.zeros(3))
                manager.activate_straight_shape(kind)
                tool = manager.active_tool
                view = QtWidgets.QWidget()
                self.addCleanup(view.close)
                view.resize(600, 450)
                view.show()
                overlay = SketchPolygonSides(view)
                overlay.set_tool(tool)
                self.assertEqual(overlay.spin.value(), 6)
                self.assertFalse(overlay.isHidden())
                self.assertFalse(overlay.spin.hasFocus())
                overlay.spin.setValue(5)
                tool.place_sketch_point(np.zeros(3))
                next_point = np.array([3., 1., 0.])
                tool.draw_preview(position=next_point)
                actor = tool._preview.actor
                self.assertEqual(tool._preview.mesh.n_points, 6)
                overlay.spin.setValue(7)
                self.assertIs(tool._preview.actor, actor)
                self.assertEqual(tool._preview.mesh.n_points, 8)
                self.assertFalse(tool.set_sides(2))
                self.assertTrue(tool.place_sketch_point(next_point))
                overlay.set_tool(tool)
                self.assertTrue(overlay.isHidden())
                self.assertEqual(len(tool.points), 8)
                self.assertIsNotNone(manager.history_edit_id)
                captured = next(feature.parameters for feature in manager.history_edit_graph.features
                                if feature.id == manager.history_edit_id)
                vertices = captured['entities'][0]['points']
                self.assertEqual(len(set(vertices)), 7)
                self.assertEqual(vertices[0], vertices[-1])
                self.assertTrue(any(c['kind'] == 'polygon' for c in captured['constraints']))
