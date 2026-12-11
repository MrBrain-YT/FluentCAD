"""A circle-to-line dimension is on the chosen exact tangent, not its center."""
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


class CircleTangentDimensionTest(unittest.TestCase):
    line = ('line', ('a', 'b'))
    circle = ('circle', ('c', '@circle:1'))
    center = np.array([1., 8.])
    direction = np.array([.8, .6])
    normal = np.array([-.6, .8])

    def make_graph(self, *, fixed_center=False, fixed_radius=False):
        plane = Feature.create('Plane', 'datum_plane', {})
        points = {'a': [0, 0], 'b': [8, 6], 'c': self.center.tolist()}
        names = ('a', 'b', 'c') if fixed_center else ('a', 'b')
        constraints = [{'kind': 'fixed', 'entities': [name], 'value': points[name]} for name in names]
        if fixed_radius:
            constraints.append({'kind': 'radius', 'entities': [list(self.circle[1])], 'value': 2.})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': points,
            'entities': [{'type': 'line', 'points': ['a', 'b']}, {'type': 'circle', 'center': 'c', 'radius': 2.}],
            'constraints': constraints,
        }, plane.id)
        return FeatureGraph([plane, sketch], {'gap': 3}), sketch.id

    def dimensions(self, state):
        return [dimension_from_selection('circle_tangent_distance', [self.circle, self.line], state,
                                        rim_pick=self.center + side * 2 * self.normal)
                for side in (-1, 1)]

    def test_both_rim_sides_annotate_exact_contacts_and_reopen_with_same_branch(self):
        graph, sketch = self.make_graph()
        before = graph.results[sketch].constraint_status
        near, far = self.dimensions(before)
        self.assertEqual(near['kind'], 'circle_tangent_minus')
        self.assertEqual(far['kind'], 'circle_tangent_plus')
        self.assertAlmostEqual(near['value'], 3.8)
        self.assertAlmostEqual(far['value'], 7.8)
        for side, dimension in zip((-1, 1), (near, far)):
            dimension['placement'] = [5, 10]
            anchor, paths, _ = dimension_annotation(dimension, before, {})
            np.testing.assert_allclose(anchor, [5, 10])
            contact, witness = paths[2]
            np.testing.assert_allclose(contact, self.center + side * 2 * self.normal)
            self.assertAlmostEqual(np.dot(witness - contact, self.normal), 0.)
            self.assertAlmostEqual(np.linalg.norm(paths[1][2] - paths[1][1]), dimension['value'])

        # Reverse the line direction, not the chosen world-space tangent.
        reversed_line = ('line', ('b', 'a'))
        oriented = dimension_from_selection('circle_tangent_distance', [reversed_line, self.circle], before,
                                           rim_pick=self.center - 2 * self.normal)
        self.assertEqual(oriented['kind'], near['kind'])
        self.assertEqual(oriented['entities'], near['entities'])
        self.assertAlmostEqual(oriented['value'], near['value'])

        candidate = update_sketch_dimension(graph, sketch, near, 'gap + 2')
        state = candidate.results[sketch].constraint_status
        self.assertEqual(state.degrees_of_freedom, before.degrees_of_freedom - 1)
        np.testing.assert_allclose(state.points['c'], self.center + 1.2 * self.normal)
        self.assertEqual(state.radii['@circle:1'], 2.)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'tangent.fcad'
            save_snapshot(path, None, [], [], feature_graph=candidate)
            restored = load_snapshot(path, include_feature_graph=True)[-1]
        saved = restored.features[-1].parameters['constraints'][-1]
        self.assertEqual(saved['kind'], near['kind'])
        self.assertEqual(saved['placement'], [5, 10])
        restored.set_parameters({'gap': 4})
        self.assertAlmostEqual(measure_dimension(saved, restored.results[sketch].constraint_status), 6)
        driven = update_sketch_dimension(restored, sketch, saved, '', 2, driven=True, parameter_name='clearance')
        self.assertAlmostEqual(driven.measurements[sketch]['clearance'], 6)

    def test_intersecting_line_preserves_both_real_tangent_contacts(self):
        graph, sketch = self.make_graph()
        params = graph.features[-1].parameters
        center = self.normal  # The line crosses the radius-2 circle at a 1 mm offset.
        params['points']['c'] = center.tolist()
        graph.edit(sketch, parameters=params)
        state = graph.results[sketch].constraint_status
        for side, gap in ((-1, 1), (1, 3)):
            expected = center + side * 2 * self.normal
            dimension = dimension_from_selection('circle_tangent_distance', [self.line, self.circle],
                                                 state, rim_pick=expected)
            self.assertAlmostEqual(dimension['value'], gap)
            _, leaders, _ = dimension_annotation(dimension, state, {})
            np.testing.assert_allclose(leaders[2][0], expected, atol=1e-9)

    def test_a_fixed_center_can_size_radius_but_a_fully_fixed_pair_rejects(self):
        graph, sketch = self.make_graph(fixed_center=True)
        state = graph.results[sketch].constraint_status
        near, _ = self.dimensions(state)
        new = update_sketch_dimension(graph, sketch, near, '5').results[sketch].constraint_status
        self.assertAlmostEqual(new.radii['@circle:1'], .8)
        np.testing.assert_allclose(new.points['c'], self.center)

        graph, sketch = self.make_graph(fixed_center=True, fixed_radius=True)
        initial = graph.to_data()
        state = graph.results[sketch].constraint_status
        with self.assertRaisesRegex(ValueError, 'conflict'):
            update_sketch_dimension(graph, sketch, near, '5')
        with self.assertRaisesRegex(ValueError, 'native straight segment and circle'):
            update_sketch_dimension(graph, sketch, {**near, 'entities': [['a', 'b'], ['a', '@circle:1']]}, '5')
        with self.assertRaisesRegex(ValueError, 'one side'):
            dimension_from_selection('circle_tangent_distance', [self.circle, self.line], state,
                                     rim_pick=self.center + 2 * self.direction)
        self.assertIsNone(dimension_from_selection('circle_tangent_distance', [('arc', ('a', 'b', 'c')), self.line],
                                                  state, rim_pick=self.center))
        self.assertEqual(graph.to_data(), initial)

    def test_native_circle_first_click_sets_rim_branch_before_line_pick_and_edit(self):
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

        manager.start_sketch_dimension('circle_tangent_distance', value_editor)
        session = manager.sketch_modifier
        move(self.center - 2 * self.normal, True)
        self.assertEqual(session.first, self.circle)
        move(self.center + 2 * self.normal, True)  # pick another side before choosing the line
        move((4, 3), True)
        self.assertEqual(session.pending['kind'], 'circle_tangent_plus')
        actors = session.dimension_actors.actors
        move((7, 10))
        self.assertEqual(session.dimension_actors.actors, actors)
        move((7, 10), True)
        move(manager.history_dimension_labels[max(manager.history_dimension_labels)][0][:2], True)
        self.assertEqual(calls, ['circle_tangent_plus', 'circle_tangent_plus'])
        definition = session._sketch()[1]['constraints'][-1]
        state = manager.history_edit_graph.results[sketch].constraint_status
        self.assertAlmostEqual(measure_dimension(definition, state), 10)


if __name__ == '__main__':
    unittest.main()
