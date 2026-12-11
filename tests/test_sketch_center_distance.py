"""Exact circular-center dimensions, real picks, and persisted constraints."""
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import pyvista as pv

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.ActionManager import ActionManager
from UI.model.constraints import arc_center_radius, center_dimension_location
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_dimensions import (
    dimension_annotation, dimension_from_selection, measure_dimension, update_sketch_dimension,
)
from UI.model.snapshot import load_snapshot, save_snapshot


class CenterDistanceDimensionTest(unittest.TestCase):
    arc = ('arc_center', ('a', 'b', 'm'))
    circle = ('point', ('c',))

    def make_graph(self, *, fix_arc=False):
        plane = Feature.create('Plane', 'datum_plane', {})
        points = {'c': [-3, 0], 'a': [6, 1], 'b': [4, 3], 'm': [4, -1], 'p': [0, 5]}
        ids = ('c', 'a', 'b', 'm') if fix_arc else ('c',)
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': points,
            'entities': [{'type': 'circle', 'center': 'c', 'radius': 1.5},
                         {'type': 'arc', 'points': ['a', 'b', 'm']}],
            'constraints': [{'kind': 'fixed', 'entities': [name], 'value': points[name]} for name in ids],
        }, plane.id)
        return FeatureGraph([plane, sketch], {'gap': 7}), sketch.id

    def test_exact_circumcenter_seed_translates_arc_keeps_shape_and_reopens(self):
        graph, sketch = self.make_graph()
        state = graph.results[sketch].constraint_status
        dimension = dimension_from_selection('center_distance', [self.circle, self.arc], state)
        self.assertAlmostEqual(dimension['value'], np.sqrt(50))
        dimension['placement'] = [2, -5]
        anchor, paths, _ = dimension_annotation(dimension, state, {})
        np.testing.assert_array_equal(anchor, [2, -5])
        np.testing.assert_allclose(paths[0][0], [-3, 0])
        np.testing.assert_allclose(paths[2][0], [4, 1])
        candidate = update_sketch_dimension(graph, sketch, dimension, 'gap + 3')
        solved = candidate.results[sketch].constraint_status
        self.assertEqual(solved.degrees_of_freedom, state.degrees_of_freedom - 1)
        expected = (10 / np.sqrt(50) - 1) * np.array([7., 1.])
        for name in self.arc[1]:
            np.testing.assert_allclose(solved.points[name], state.points[name] + expected)
        np.testing.assert_allclose(solved.points['c'], state.points['c'])
        _, radius = arc_center_radius(*(solved.points[name] for name in self.arc[1]))
        self.assertAlmostEqual(radius, 2.)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'centers.fcad'
            save_snapshot(path, None, [], [], feature_graph=candidate)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(candidate.to_data(), reopened.to_data())
        reopened.set_parameters({'gap': 9})
        self.assertAlmostEqual(measure_dimension(dimension, reopened.results[sketch].constraint_status), 12)
        measured = update_sketch_dimension(reopened, sketch, dimension, '', 1, driven=True, parameter_name='centerGap')
        self.assertAlmostEqual(measured.measurements[sketch]['centerGap'], 12)
        self.assertEqual(measured.results[sketch].constraint_status.degrees_of_freedom, state.degrees_of_freedom)

    def test_arc_to_arc_selection_uses_distinct_circumcenters_not_chord_midpoints(self):
        graph, sketch = self.make_graph()
        params = graph.features[-1].parameters
        params['points'].update({'x': [0, 7], 'y': [-2, 5], 'z': [-2, 9]})
        params['entities'].append({'type': 'arc', 'points': ['x', 'y', 'z']})
        graph.edit(sketch, parameters=params)
        initial = graph.results[sketch].constraint_status
        target = ('arc_center', ('x', 'y', 'z'))
        dimension = dimension_from_selection('center_distance', [self.arc, target], initial)
        self.assertAlmostEqual(dimension['value'], np.sqrt(72.))
        changed = update_sketch_dimension(graph, sketch, dimension, '10')
        final = changed.results[sketch].constraint_status
        self.assertAlmostEqual(measure_dimension(dimension, final), 10.)
        self.assertEqual(final.degrees_of_freedom, initial.degrees_of_freedom - 1)

    def test_invalid_operand_shallow_geometry_and_conflict_do_not_mutate(self):
        graph, sketch = self.make_graph(fix_arc=True)
        state = graph.results[sketch].constraint_status
        before = graph.to_data()
        dimension = dimension_from_selection('center_distance', [self.arc, self.circle], state)
        with self.assertRaisesRegex(ValueError, 'conflict'):
            update_sketch_dimension(graph, sketch, dimension, '9')
        with self.assertRaisesRegex(ValueError, 'native arc center'):
            update_sketch_dimension(graph, sketch, {**dimension, 'entities': ['c', ['a', 'b', 'p']]}, '8')
        near_line = {'a': np.array([0, 0]), 'b': np.array([10, 0]), 'm': np.array([5, 1e-10])}
        with self.assertRaisesRegex(ValueError, 'too shallow'):
            center_dimension_location(self.arc[1], near_line.__getitem__)
        self.assertEqual(before, graph.to_data())

    def test_native_circle_and_arc_edge_picks_place_and_edit_exact_centers(self):
        graph, sketch = self.make_graph()
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.parametric_graph = graph
        manager.start_history_sketch(sketch)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 10
        plotter.show(auto_close=False)
        calls = []

        def value_editor(dimension, preview):
            calls.append(dimension['kind'])
            return preview(str(8 + len(calls)))

        def move(point, click=False):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*point, 0., 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager._on_hover()
            if click:
                manager._on_click()

        manager.start_sketch_dimension('center_distance', value_editor)
        session = manager.sketch_modifier
        move((-3, 1.5), True)
        self.assertEqual(session.first, self.circle)
        move((4 + np.sqrt(2), 1 - np.sqrt(2)), True)
        self.assertEqual(session.pending['kind'], 'center_distance')
        self.assertEqual(session.pending['entities'], ['c', ['a', 'b', 'm']])
        actors = session.dimension_actors.actors
        move((2, -3))
        self.assertEqual(session.dimension_actors.actors, actors)
        move((2, -3), True)
        move(manager.history_dimension_labels[max(manager.history_dimension_labels)][0][:2], True)
        self.assertEqual(calls, ['center_distance', 'center_distance'])
        state = manager.history_edit_graph.results[sketch].constraint_status
        self.assertAlmostEqual(measure_dimension(session._sketch()[1]['constraints'][-1], state), 10)


if __name__ == '__main__':
    unittest.main()
