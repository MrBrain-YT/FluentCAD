"""Measurement picking never changes the modeling tool's selection."""
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import build123d as cad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))

from UI.model.measure_selection import MeasureSelection


class MeasureSelectionTest(unittest.TestCase):
    def setUp(self):
        shape = cad.Box(5, 6, 7)
        actor = Mock(GetVisibility=Mock(return_value=True))
        self.manager = manager = SimpleNamespace(current_part=shape, plotter=SimpleNamespace(actors={'main_part': actor}),
                                                 selected_face_id=0, selected_face_ids={0},
                                                 selected_vertices={}, selected_edge_indices=set(),
                                                 project_selection=Mock(keys=Mock(return_value={('body', 0)})))
        manager._get_face_under_mouse = Mock(return_value=(0, None))
        manager._vertex_on_face = Mock(return_value=None)
        manager._edge_on_face = Mock(return_value=None)
        self.selection = MeasureSelection(manager)

    def test_prefers_vertex_then_edge_then_face_and_keeps_model_selection(self):
        self.assertEqual(self.selection.pick().kind, 'face')
        self.manager._edge_on_face.return_value = 1
        self.assertEqual(self.selection.pick().kind, 'edge')
        self.manager._vertex_on_face.return_value = (2.5, 3., 3.5)
        self.assertEqual(self.selection.pick().identity, (2.5, 3., 3.5))
        self.assertEqual(self.selection.pick('body').kind, 'body')
        self.assertEqual(self.manager.selected_face_ids, {0})
        self.assertEqual(self.manager.selected_vertices, {})

    def test_exact_filter_resolves_only_the_requested_topology(self):
        self.manager._edge_on_face.return_value = 1
        self.manager._vertex_on_face.return_value = (2.5, 3., 3.5)
        for key in ('face', 'edge', 'vertex'):
            self.assertEqual(self.selection.pick(key).kind, key)
        self.manager._edge_on_face.return_value = None
        self.assertIsNone(self.selection.pick('edge'))

    def test_preselection_order_and_body_filter(self):
        self.manager.selected_edge_indices.add(2)
        self.manager.selected_vertices[(2.5, 3., 3.5)] = Mock()
        self.assertEqual([target.kind for target in self.selection.preselected()], ['vertex', 'edge', 'face'])
        self.assertEqual([target.kind for target in self.selection.preselected('body')], ['body'])

    def test_hidden_and_changed_geometry_are_not_measurement_targets(self):
        self.manager.plotter.actors['main_part'].GetVisibility.return_value = False
        self.assertIsNone(self.selection.pick())

    def test_exact_circular_edge_center_is_a_face_snap_even_with_a_cylindrical_wall(self):
        self.manager.current_part = cylinder = cad.Cylinder(3.25, 10.).translate((8., 4., 13.))
        wall_index = next(i for i, face in enumerate(cylinder.faces())
                          if face.geom_type == cad.GeomType.CYLINDER)
        snaps = MeasureSelection(self.manager)._face_snap_points(wall_index)
        self.assertIn((8., 4., 8.), snaps)
        self.assertIn((8., 4., 18.), snaps)
        self.manager._get_face_under_mouse.assert_not_called()
        self.manager.current_part = cad.Box(4, 4, 4)
        self.assertEqual(self.selection.preselected(), [])
        self.assertIsNone(self.selection.pick())


if __name__ == '__main__':
    unittest.main()
