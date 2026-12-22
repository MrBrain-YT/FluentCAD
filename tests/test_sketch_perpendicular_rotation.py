"""A perpendicular relation preserves the angle, not world-axis orientation."""
import math
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import numpy as np

from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph, RebuildError
from UI.model.sketch_drag import move_sketch_point
from UI.model.sketch_dimensions import update_sketch_dimension
from UI.model.snapshot import load_snapshot, save_snapshot


class PerpendicularRotationTest(unittest.TestCase):
    def make_corner(self, *, fixed_origin=True, horizontal=False):
        plane = Feature.create('Plane', 'datum_plane', {})
        constraints = [
            {'kind': 'distance', 'entities': ['a', 'b'], 'value': 4.},
            {'kind': 'distance', 'entities': ['b', 'c'], 'value': 3.},
            {'kind': 'perpendicular', 'entities': [['a', 'b'], ['b', 'c']]},
        ]
        if fixed_origin:
            constraints.append({'kind': 'fixed', 'entities': ['a'], 'value': [0., 0.]})
        if horizontal:
            constraints.append({'kind': 'horizontal', 'entities': [['a', 'b']]})
        sketch = Feature.create('Corner', 'planar_sketch', {
            'points': {'a': [0., 0.], 'b': [4., 0.], 'c': [4., 3.]},
            'entities': [{'type': 'line', 'points': ['a', 'b']},
                         {'type': 'line', 'points': ['b', 'c']}],
            'constraints': constraints,
        }, plane.id)
        return FeatureGraph([plane, sketch]), sketch.id

    def assert_corner(self, graph, sketch, angle, *, width=4., length=3.):
        state = graph.results[sketch].constraint_status
        a, b, c = (state.points[name] for name in ('a', 'b', 'c'))
        first, second = b-a, c-b
        direction = np.array([math.cos(angle), math.sin(angle)])
        np.testing.assert_allclose(first, width*direction, atol=1e-6)
        np.testing.assert_allclose(second, length*np.array([-direction[1], direction[0]]), atol=1e-6)
        self.assertAlmostEqual(float(first @ second), 0., places=6)
        return state

    def test_pivot_drag_rotates_both_lines_without_adding_constraints(self):
        graph, sketch = self.make_corner()
        original = graph.to_data()
        self.assertEqual(self.assert_corner(graph, sketch, 0.).degrees_of_freedom, 1)
        self.assertEqual(self.assert_corner(graph, sketch, 0.).movable_points, {'b', 'c'})
        candidate = graph
        for degrees in (30, 75, 120, 179, 225, 270, 315, 360):
            angle = math.radians(degrees)
            target = 4.*np.array([math.cos(angle), math.sin(angle)])
            candidate = move_sketch_point(candidate, sketch, 'b', target)
            state = self.assert_corner(candidate, sketch, angle)
            np.testing.assert_allclose(state.points['a'], [0., 0.], atol=1e-7)
            self.assertEqual(state.degrees_of_freedom, 1)
            self.assertEqual(candidate.features[-1].parameters['constraints'],
                             graph.features[-1].parameters['constraints'])
        self.assertEqual(graph.to_data(), original)

    def test_no_origin_lock_retains_two_translations_and_rotation(self):
        graph, sketch = self.make_corner(fixed_origin=False)
        self.assertEqual(self.assert_corner(graph, sketch, 0.).degrees_of_freedom, 3)
        angle = math.radians(-38.)
        position = [4.*math.cos(angle), 4.*math.sin(angle)]
        candidate = move_sketch_point(graph, sketch, 'b', position)
        state = candidate.results[sketch].constraint_status
        a, b, c = (state.points[name] for name in ('a', 'b', 'c'))
        np.testing.assert_allclose(b, position, atol=1e-6)
        self.assertAlmostEqual(np.linalg.norm(b-a), 4.)
        self.assertAlmostEqual(np.linalg.norm(c-b), 3.)
        self.assertAlmostEqual(float((b-a) @ (c-b)), 0., places=6)
        self.assertEqual(state.degrees_of_freedom, 3)

    def test_axis_constraint_added_explicitly_removes_rotation(self):
        graph, sketch = self.make_corner(horizontal=True)
        self.assertEqual(self.assert_corner(graph, sketch, 0.).degrees_of_freedom, 0)
        before = graph.to_data()
        with self.assertRaises((ValueError, RebuildError)):
            move_sketch_point(graph, sketch, 'b', [0., 4.])
        self.assertEqual(graph.to_data(), before)

    def test_real_history_point_move_and_archive_keep_last_oblique_pose(self):
        graph, sketch = self.make_corner()
        manager = ActionManager(None)
        manager.history_edit_id, manager.history_edit_graph = sketch, graph
        manager.render_history_sketch = Mock()
        manager.status_callback = Mock()
        angle = math.radians(53.)
        manager.move_history_point('b', 4.*np.array([math.cos(angle), math.sin(angle)]))
        candidate = manager.history_edit_graph
        self.assertIsNot(candidate, graph)
        self.assert_corner(candidate, sketch, angle)
        manager.render_history_sketch.assert_called_once()
        with TemporaryDirectory() as loc:
            path = Path(loc, 'rotated-corner.fcad')
            save_snapshot(path, None, [], [], feature_graph=candidate)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(self.assert_corner(restored, sketch, angle).degrees_of_freedom, 1)
        # A driving length changes without introducing an implicit angle
        # dimension or silently dropping the perpendicular relation.
        second_length = restored.features[-1].parameters['constraints'][1]
        changed = update_sketch_dimension(restored, sketch, second_length, '5', 1)
        state = changed.results[sketch].constraint_status
        first = state.points['b'] - state.points['a']
        second = state.points['c'] - state.points['b']
        self.assertAlmostEqual(np.linalg.norm(first), 4.)
        self.assertAlmostEqual(np.linalg.norm(second), 5.)
        self.assertAlmostEqual(float(first @ second), 0., places=6)
        self.assertEqual(state.degrees_of_freedom, 1)
        self.assertEqual({entry['kind'] for entry in changed.features[-1].parameters['constraints']},
                         {'fixed', 'distance', 'perpendicular'})
        again = move_sketch_point(changed, sketch, 'b', 4.*np.array([math.cos(angle), math.sin(angle)]))
        self.assert_corner(again, sketch, angle, length=5.)
