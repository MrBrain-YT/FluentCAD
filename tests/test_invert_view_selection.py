"""Invert selection through the same CAD/VTK path as a filtered selection box."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pyvista as pv

from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph


class InvertViewSelectionTest(unittest.TestCase):
    def test_inverts_faces_in_active_view_without_touching_other_selection_types(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 440))
        self.addCleanup(plotter.close)
        owner = LayoutManager.__new__(LayoutManager)
        owner.plotter = plotter
        manager = owner.action_manager = ActionManager(plotter)
        first = Feature.create('Bracket', 'primitive', {'type': 'box', 'dimensions': [6, 4, 3]})
        manager.install_parametric_graph(FeatureGraph([first]))
        plotter.view_isometric()
        plotter.show(auto_close=False)
        manager.scene_filters = {'face'}
        manager.scene_priority = 'face'
        manager.selected_face_ids = {0}
        manager.selected_edge_indices = {0}
        owner.invert_view_selection()
        self.assertEqual(manager.selected_face_ids, set(range(1, 6)))
        self.assertEqual(manager.selected_edge_indices, {0})
        owner.invert_view_selection()
        self.assertEqual(manager.selected_face_ids, {0})

    def test_bounds_stay_inside_active_pane(self):
        owner = LayoutManager.__new__(LayoutManager)
        owner.plotter = SimpleNamespace(ren_win=SimpleNamespace(GetSize=lambda: (601, 441)),
                                        renderer=SimpleNamespace(GetViewport=lambda: (.5, .5, 1., 1.)))
        manager = owner.action_manager = SimpleNamespace(scene_selection_enabled=lambda: True,
                                                         select_scene_rectangle=Mock())
        owner.invert_view_selection()
        manager.select_scene_rectangle.assert_called_once_with((300, 220), (600, 440),
                                                                crossing=True, extend=True, toggle=True)
