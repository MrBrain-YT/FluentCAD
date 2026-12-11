"""Centerline diameter is a true diametric, not radial, sketch dimension."""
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
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_dimensions import (
    dimension_annotation, dimension_from_selection, measure_dimension, update_sketch_dimension,
)
from UI.model.snapshot import load_snapshot, save_snapshot


class AxisDiameterDimensionTest(unittest.TestCase):
    axis = ('axis', ('a', 'b'))
    point = ('point', ('p',))

    def make_graph(self, *, fixed=False):
        plane = Feature.create('Plane', 'datum_plane', {})
        points = {'a': [0, 0], 'b': [8, 6], 'p': [5, 0], 'c': [2, 5], 'd': [9, 5]}
        constraints = [{'kind': 'fixed', 'entities': [name], 'value': points[name]}
                       for name in ('a', 'b', 'p')] if fixed else []
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': points,
            'entities': [{'type': 'line', 'points': ['a', 'b'], 'centerline': True},
                         {'type': 'line', 'points': ['c', 'd']}],
            'constraints': constraints,
        }, plane.id)
        return FeatureGraph([plane, sketch], {'shell': 4}), sketch.id

    def test_oblique_axis_drives_half_the_displayed_size_and_saves(self):
        graph, sketch = self.make_graph()
        state = graph.results[sketch].constraint_status
        dimension = dimension_from_selection('axis_diameter', [self.point, self.axis], state)
        self.assertEqual(dimension['entities'], [['b', 'a'], 'p'])
        self.assertAlmostEqual(dimension['value'], 6)
        dimension['placement'] = [1, -5]
        anchor, lines, value = dimension_annotation(dimension, state, {})
        np.testing.assert_allclose(anchor, [1, -5])
        np.testing.assert_allclose(lines[1][2] - lines[1][1], [3.6, -4.8])
        self.assertEqual(value, '⌀6')
        candidate = update_sketch_dimension(graph, sketch, dimension, '2 * shell + 2')
        solved = candidate.results[sketch].constraint_status
        self.assertEqual(solved.degrees_of_freedom, state.degrees_of_freedom - 1)
        np.testing.assert_allclose(solved.points['p'], [6.2, -1.6])
        for name in ('a', 'b', 'c', 'd'):
            np.testing.assert_array_equal(solved.points[name], state.points[name])
        self.assertAlmostEqual(measure_dimension(dimension, solved), 10)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'axis.fcad'
            save_snapshot(path, None, [], [], feature_graph=candidate)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(candidate.to_data(), reopened.to_data())
        reopened.set_parameters({'shell': 5})
        self.assertAlmostEqual(measure_dimension(dimension, reopened.results[sketch].constraint_status), 12)

    def test_selection_requires_centerline_and_conflicts_do_not_mutate(self):
        graph, sketch = self.make_graph(fixed=True)
        initial = graph.to_data()
        state = graph.results[sketch].constraint_status
        self.assertIsNone(dimension_from_selection('axis_diameter', [self.point, ('line', ('a', 'b'))], state))
        dimension = dimension_from_selection('axis_diameter', [self.axis, self.point], state)
        for value, error in [('0', 'positive'), ('7', 'conflict')]:
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, error):
                    update_sketch_dimension(graph, sketch, dimension, value)
                self.assertEqual(graph.to_data(), initial)

    def test_real_viewport_point_then_axis_place_and_edit(self):
        graph, sketch = self.make_graph()
        plotter = pv.Plotter(off_screen=True, window_size=(640, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.parametric_graph = graph
        manager.start_history_sketch(sketch)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 14
        plotter.show(auto_close=False)
        calls = []

        def value_editor(dimension, preview):
            calls.append(dimension['kind'])
            return preview(str(8 + 2 * len(calls)))

        def move(point, click=False):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*point, 0., 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager._on_hover()
            if click:
                manager._on_click()

        manager.start_sketch_dimension('axis_diameter', value_editor)
        session = manager.sketch_modifier
        move((5, 0), True)
        self.assertEqual(session.first, self.point)
        move((6, 5), True)
        self.assertIsNone(session.pending)
        move((4, 3), True)
        self.assertEqual(session.pending['kind'], 'axis_diameter')
        actors = session.dimension_actors.actors
        move((2, -4))
        self.assertEqual(session.dimension_actors.actors, actors)
        move((2, -4), True)
        move(manager.history_dimension_labels[0][0][:2], True)
        self.assertEqual(calls, ['axis_diameter', 'axis_diameter'])
        state = manager.history_edit_graph.results[sketch].constraint_status
        self.assertAlmostEqual(measure_dimension(session._sketch()[1]['constraints'][0], state), 12)


if __name__ == '__main__':
    unittest.main()
