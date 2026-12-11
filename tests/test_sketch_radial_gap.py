"""Concentric circle clearance via dimension selection, solver and viewport."""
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


class RadialGapTest(unittest.TestCase):
    outer = ('circle', ('o', '@circle:0'))
    inner = ('circle', ('i', '@circle:1'))

    def make_graph(self, *, inner_center=(0, 0), fixed_inner=False, fixed_outer=False):
        plane = Feature.create('Plane', 'datum_plane', {})
        constraints = []
        if fixed_inner:
            constraints.append({'kind': 'radius', 'entities': [list(self.inner[1])], 'value': 3.})
        if fixed_outer:
            constraints.append({'kind': 'radius', 'entities': [list(self.outer[1])], 'value': 6.})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'o': [0, 0], 'i': list(inner_center)},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 6.},
                         {'type': 'circle', 'center': 'i', 'radius': 3.}],
            'constraints': constraints,
        }, plane.id)
        return FeatureGraph([plane, sketch], {'space': 3}), sketch.id

    def test_radial_gap_drives_only_one_degree_follows_expression_and_reopens(self):
        graph, sketch = self.make_graph(fixed_inner=True)
        initial = graph.results[sketch].constraint_status
        dimension = dimension_from_selection('auto', [self.outer, self.inner], initial)
        self.assertEqual(dimension['entities'], [list(self.inner[1]), list(self.outer[1])])
        self.assertEqual(dimension['value'], 3.)
        dimension['placement'] = [0, 8]
        anchor, paths, text = dimension_annotation(dimension, initial, {})
        np.testing.assert_allclose(anchor, [0, 8])
        np.testing.assert_allclose(paths[1][1:3], [(0, 3), (0, 6)])
        self.assertEqual(text, '3')
        graph = update_sketch_dimension(graph, sketch, dimension, 'space + 2')
        state = graph.results[sketch].constraint_status
        self.assertEqual(state.degrees_of_freedom, initial.degrees_of_freedom - 1)
        self.assertEqual(state.radii[self.inner[1][1]], 3.)
        self.assertEqual(state.radii[self.outer[1][1]], 8.)
        for name, point in initial.points.items():
            np.testing.assert_allclose(state.points[name], point)
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'clearance.fcad'
            save_snapshot(path, None, [], [], feature_graph=graph)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), graph.to_data())
        reopened.set_parameters({'space': 4})
        state = reopened.results[sketch].constraint_status
        self.assertAlmostEqual(measure_dimension(dimension, state), 6)
        reference = update_sketch_dimension(reopened, sketch, dimension, '', 1, driven=True, parameter_name='gap')
        self.assertAlmostEqual(reference.measurements[sketch]['gap'], 6)
        self.assertEqual(reference.results[sketch].constraint_status.degrees_of_freedom, initial.degrees_of_freedom)

    def test_invalid_pairs_and_fixed_values_do_not_change_original(self):
        graph, sketch = self.make_graph(inner_center=(0, .5))
        self.assertIsNone(dimension_from_selection('auto', [self.inner, self.outer],
                                                  graph.results[sketch].constraint_status))
        graph, sketch = self.make_graph(fixed_inner=True, fixed_outer=True)
        dimension = dimension_from_selection('auto', [self.inner, self.outer], graph.results[sketch].constraint_status)
        before = graph.to_data()
        for value, error in (('0', 'positive'), ('4', 'conflict')):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, error):
                    update_sketch_dimension(graph, sketch, dimension, value)
                self.assertEqual(graph.to_data(), before)

    def test_viewport_circle_pair_uses_stable_preview_and_existing_inline_edit_route(self):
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
            return preview(str(3 + len(calls)))

        def move(world, click=False):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*world, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager._on_hover()
            if click:
                manager._on_click()

        manager.start_sketch_dimension('auto', value_editor)
        move((0, 6, 0), True)
        self.assertEqual(manager.sketch_modifier.pending['kind'], 'diameter')
        move((0, 3, 0), True)
        session = manager.sketch_modifier
        self.assertEqual(session.pending['kind'], 'radial_gap')
        actors = session.dimension_actors.actors
        move((7, 2, 0))
        self.assertEqual(session.dimension_actors.actors, actors)
        move((7, 2, 0), True)
        move(manager.history_dimension_labels[0][0], True)
        self.assertEqual(calls, ['radial_gap', 'radial_gap'])
        state = manager.history_edit_graph.results[sketch].constraint_status
        self.assertEqual(state.radii[self.inner[1][1]], 3.)
        self.assertEqual(state.radii[self.outer[1][1]], 8.)


if __name__ == '__main__':
    unittest.main()
