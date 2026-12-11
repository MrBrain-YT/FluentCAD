"""Point/line and line-pair dimensions through sketch and viewport entry points."""
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
from test_sketch_dimensions import ActionManager, Feature, FeatureGraph, pv
from UI.model.sketch_dimensions import (
    dimension_annotation, dimension_from_selection, measure_dimension, update_sketch_dimension,
)
import unittest
from UI.model.snapshot import load_snapshot, save_snapshot


class PerpendicularDimensionsTest(unittest.TestCase):
    def make_sketch(self, *, fixed=()):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [8, 6], 'c': [5, 0], 'd': [13, 6]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}, {'type': 'line', 'points': ['d', 'c']}],
            'constraints': [{'kind': 'fixed', 'entities': [point], 'value': value} for point, value in fixed],
        }, plane.id)
        return sketch.id, FeatureGraph([plane, sketch], {'gap': 3})

    a = ('line', ('a', 'b'))
    b = ('line', ('d', 'c'))
    point = ('point', ('c',))

    def test_oblique_negative_side_preserves_orientation_and_remaining_freedoms(self):
        for target, kind in ((self.point, 'point_line_distance'), (self.b, 'parallel_line_distance')):
            with self.subTest(kind=kind):
                sketch, graph = self.make_sketch()
                state = graph.results[sketch].constraint_status
                dimension = dimension_from_selection('auto', [self.a, target], state)
                self.assertEqual(dimension['kind'], kind)
                self.assertEqual(dimension['entities'][0], ['b', 'a'])
                self.assertAlmostEqual(dimension['value'], 3)
                dimension['placement'] = [10., -4.]
                anchor, paths, label = dimension_annotation(dimension, state, {})
                np.testing.assert_array_equal(anchor, [10, -4])
                np.testing.assert_allclose(paths[1][2] - paths[1][1], [1.8, -2.4])
                self.assertEqual(label, '3')

                candidate = update_sketch_dimension(graph, sketch, dimension, 'gap + 2')
                solved = candidate.results[sketch].constraint_status
                self.assertEqual(solved.degrees_of_freedom, state.degrees_of_freedom - 1)
                self.assertAlmostEqual(measure_dimension(dimension, solved), 5)
                for name in ('a', 'b'):
                    np.testing.assert_array_equal(solved.points[name], state.points[name])
                if kind == 'parallel_line_distance':
                    np.testing.assert_allclose(solved.points['d'] - solved.points['c'], [8, 6])
                np.testing.assert_allclose(solved.points['c'], [6.2, -1.6])
                with TemporaryDirectory() as directory:
                    path = Path(directory) / "gap.fcad"
                    save_snapshot(path, None, [], [], feature_graph=candidate)
                    restored = load_snapshot(path, include_feature_graph=True)[-1]
                entry, = restored.features[-1].parameters['constraints']
                self.assertEqual(entry['value'], 'gap + 2')
                self.assertEqual(entry['placement'], [10., -4.])
                self.assertAlmostEqual(measure_dimension(entry, restored.results[sketch].constraint_status), 5)

    def test_fixed_geometry_rejects_conflict_without_mutation(self):
        sketch, graph = self.make_sketch(fixed=[('a', [0, 0]), ('b', [8, 6]), ('c', [5, 0])])
        dimension = dimension_from_selection('auto', [self.point, self.a], graph.results[sketch].constraint_status)
        before = graph.features
        with self.assertRaisesRegex(ValueError, 'constraints conflict'):
            update_sketch_dimension(graph, sketch, dimension, '6')
        self.assertEqual(graph.features, before)

    def test_viewport_line_first_can_select_parallel_line_place_and_edit(self):
        sketch, graph = self.make_sketch()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.history_edit_id, manager.history_edit_graph = sketch, graph
        manager.sketch_editing = True
        manager.activated_sketch_id = 1
        manager.sketchs_data[1] = {'sketch_func': []}
        manager.parametric_graph = graph
        manager.render_history_sketch()
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 13
        plotter.show(auto_close=False)
        calls = []

        def accept(dimension, preview):
            calls.append(dimension['kind'])
            return preview('4' if len(calls) == 1 else '5')

        def move(world, *, click=False):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*world, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager._on_hover()
            if click:
                manager._on_click()

        manager.start_sketch_dimension('auto', accept)
        move((2, 1.5, 0), click=True)
        self.assertEqual(manager.sketch_modifier.pending['kind'], 'distance')
        move((10, 3.75, 0), click=True)
        session = manager.sketch_modifier
        self.assertEqual(session.pending['kind'], 'parallel_line_distance')
        actors = session.dimension_actors.actors
        move((11, -3, 0))
        self.assertEqual(session.dimension_actors.actors, actors)
        move((11, -3, 0), click=True)
        move(manager.history_dimension_labels[0][0], click=True)
        self.assertEqual(calls, ['parallel_line_distance', 'parallel_line_distance'])
        saved, = manager.history_edit_graph.features[-1].parameters['constraints']
        self.assertEqual(saved['value'], 5.)


if __name__ == '__main__':
    unittest.main()
