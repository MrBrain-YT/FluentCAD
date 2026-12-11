"""Regular polygon constraints are real, selectable solver relationships."""
from pathlib import Path
import math
import sys
import unittest
from types import SimpleNamespace

import numpy as np
import pyvista as pv

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.ActionManager import ActionManager
from UI.model.constraints import Constraint, solve_constraints
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_capture import capture_sketch
from UI.model.sketch_drag import move_sketch_point
from UI.model.sketch_polygon_constraint import IncompletePolygon, polygon_constraint
from UI.model.tools.StraightShape import shape_points


class PolygonConstraintTest(unittest.TestCase):
    def assert_regular(self, ordered, points):
        vertices = np.asarray([points[side[0]] for side in ordered])
        vectors = np.roll(vertices, -1, axis=0) - vertices
        lengths = np.linalg.norm(vectors, axis=1)
        self.assertGreater(lengths.min(), .01)
        np.testing.assert_allclose(lengths, lengths[0], atol=1e-7)
        following = np.roll(vectors, -1, axis=0)
        np.testing.assert_allclose(np.sum(vectors * following, axis=1) / lengths**2,
                                   math.cos(2 * math.pi / len(ordered)), atol=1e-7)

    def test_unordered_sides_make_one_regular_polygon_with_four_free_degrees(self):
        points = {'a': [0, 0], 'b': [4, 0], 'c': [5, 2], 'd': [0, 3]}
        entry = polygon_constraint([('d', 'a'), ('c', 'b'), ('c', 'd'), ('a', 'b')], points)
        result = solve_constraints(points, {}, [Constraint('polygon', tuple(map(tuple, entry['entities'])))])
        self.assert_regular(entry['entities'], result.points)
        self.assertEqual(result.degrees_of_freedom, 4)
        self.assertFalse(result.redundant)

    def test_invalid_selection_rejects_open_and_self_crossing_loops(self):
        points = {'a': [0, 0], 'b': [5, 0], 'c': [5, 3], 'd': [0, 3]}
        with self.assertRaises(IncompletePolygon):
            polygon_constraint([('a', 'b'), ('b', 'c'), ('c', 'd')], points)
        with self.assertRaisesRegex(ValueError, 'convex'):
            polygon_constraint([('a', 'c'), ('c', 'b'), ('b', 'd'), ('d', 'a')], points)

    def test_builtin_polygon_tools_create_one_constraint_and_stay_regular_when_dragged(self):
        origin = np.zeros(3)
        u, v = np.eye(3)[:2]
        for kind in ('polygon', 'circumscribed_polygon', 'edge_polygon'):
            with self.subTest(kind=kind):
                tool = SimpleNamespace(type='line', kind=kind, points=shape_points(
                    kind, [origin, np.array([3., 1., 0.])], origin, u, v, sides=6))
                definition = capture_sketch({'sketch_func': [tool]}, origin, u, v)
                entry, = definition['constraints']
                self.assertEqual(entry['kind'], 'polygon')
                names = definition['entities'][0]['points']
                self.assertEqual(names[0], names[-1])
                plane = Feature.create('Plane', 'datum_plane', {})
                sketch = Feature.create('Sketch', 'planar_sketch', definition, plane.id)
                graph = FeatureGraph([plane, sketch])
                graph = move_sketch_point(graph, sketch.id, names[0],
                                          np.asarray(definition['points'][names[0]]) + (.7, .4))
                state = graph.results[sketch.id].constraint_status
                self.assert_regular(entry['entities'], state.points)

    def test_manual_selection_apply_pictogram_delete_and_undo(self):
        names = ['a', 'b', 'c', 'd']
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': dict(zip(names, [[0, 0], [4, 0], [5, 2], [0, 3]])),
            'entities': [{'type': 'line', 'points': names + [names[0]]}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.history_edit_id, manager.history_edit_graph = sketch.id, graph
        manager.sketch_editing = True
        manager.activated_sketch_id = 1
        manager.sketchs_data[1] = {'sketch_func': []}
        manager.render_history_sketch()
        # Launch after preselection, using the same actual segment actors as the ribbon.
        manager.set_history_selection([('entity', 0)])
        manager.start_sketch_constraint('polygon')
        session = manager.sketch_modifier
        self.assertTrue(session.has_complete_selection())
        self.assertTrue(session.apply())
        self.assertEqual(len(manager.history_constraint_badges.labels), 1)
        edge, = manager.history_edit_graph.features[-1].parameters['constraints']
        self.assert_regular(edge['entities'], manager.history_edit_graph.results[sketch.id].constraint_status.points)
        manager.stop_sketch_modifier()
        manager.set_history_selection([('constraint', 0)])
        self.assertTrue(manager.delete_history_constraints())
        self.assertFalse(manager.history_constraint_badges.labels)
        self.assertTrue(manager.undo_solid())
        self.assertEqual(len(manager.history_constraint_badges.labels), 1)


if __name__ == '__main__':
    unittest.main()
