"""Split connected sketch edges through the model and the real viewport picker."""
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
from UI.model.sketch_break import break_sketch_segment
from UI.model.snapshot import load_snapshot, save_snapshot


class SketchBreakTest(unittest.TestCase):
    def rectangle(self, *, with_extrude=False, constraints=None):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [-4, 0], 'b': [4, 0], 'c': [4, 6], 'd': [-4, 6]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c', 'd', 'a']}],
            'constraints': constraints if constraints is not None else [
                {'kind': 'horizontal', 'entities': [['a', 'b']]},
                {'kind': 'vertical', 'entities': [['b', 'c']]},
                {'kind': 'distance', 'entities': ['a', 'b'], 'value': 'width'},
            ],
        }, plane.id)
        graph = FeatureGraph([plane, sketch], {'width': 8})
        if with_extrude:
            key, = graph.results[sketch.id].profile_keys
            self.assertIsNotNone(key)
            extrude = Feature.create('Extrude', 'extrude', {
                'distance': 2, 'profile_key': key, 'profile_index': 0,
            }, sketch.id)
            graph = FeatureGraph([plane, sketch, extrude], graph.parameters)
        return graph, sketch.id

    def test_break_preserves_closed_profile_and_existing_extrusion(self):
        graph, sketch = self.rectangle(with_extrude=True)
        source = graph.to_data()
        candidate, point = break_sketch_segment(graph, sketch, 0, 0, [1, .15])
        self.assertEqual(graph.to_data(), source)
        left, right = candidate.features[1].parameters['entities']
        self.assertEqual(left['points'], ['a', point])
        self.assertEqual(right['points'], [point, 'b', 'c', 'd', 'a'])
        state = candidate.results[sketch].constraint_status
        np.testing.assert_allclose(state.points[point], [1, 0])
        constraints = candidate.features[1].parameters['constraints']
        self.assertEqual([item['kind'] for item in constraints], ['horizontal', 'horizontal', 'vertical', 'distance'])
        self.assertEqual(constraints[-1]['value'], 'width')
        self.assertAlmostEqual(candidate.latest_solid.volume, graph.latest_solid.volume)
        self.assertEqual(len(candidate.results[sketch].profiles), 1)
        old_key = graph.features[2].parameters['profile_key']
        new_key = candidate.features[2].parameters['profile_key']
        self.assertNotEqual(old_key, new_key)
        self.assertEqual(new_key, candidate.results[sketch].profile_keys[0])
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'broken.fcad'
            save_snapshot(path, candidate.latest_solid, [], [], feature_graph=candidate)
            reopened = load_snapshot(path, include_feature_graph=True)[-1]
        self.assertEqual(reopened.to_data(), candidate.to_data())
        self.assertAlmostEqual(reopened.latest_solid.volume, 96)

    def test_endpoints_and_segment_specific_relations_reject_without_change(self):
        graph, sketch = self.rectangle(constraints=[
            {'kind': 'perpendicular', 'entities': [['a', 'b'], ['b', 'c']]},
        ])
        source = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'between the endpoints'):
            break_sketch_segment(graph, sketch, 0, 0, [-4, 0])
        with self.assertRaisesRegex(ValueError, 'used by perpendicular'):
            break_sketch_segment(graph, sketch, 0, 0, [1, 0])
        self.assertEqual(graph.to_data(), source)

    def test_break_open_arc_preserves_exact_circle_and_original_support(self):
        from UI.model.profiles import indexed_sketch_edges
        plane = Feature.create('Plane', 'datum_plane', {'normal': [0, 1, 0]})
        sketch = Feature.create('Arc', 'planar_sketch', {
            'points': {'a': [-2, 0], 'b': [2, 0], 'm': [0, 3]},
            'entities': [{'type': 'arc', 'points': ['a', 'b', 'm'], 'construction': True}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        source = graph.results[sketch.id]
        normal = tuple(source.plane.z_dir)
        original = indexed_sketch_edges(source.tools[0], normal)[0][1]
        for fraction in (.24, .5, .74):
            with self.subTest(fraction=fraction):
                world = original.position_at(fraction)
                local = source.plane.to_local_coords(world)
                candidate, name = break_sketch_segment(graph, sketch.id, 0, 0, [local.X, local.Y])
                result = candidate.results[sketch.id]
                first, second = candidate.features[-1].parameters['entities']
                self.assertEqual(first['points'][:2], ['a', name])
                self.assertEqual(second['points'][:2], [name, 'b'])
                self.assertTrue(all(entity['construction'] for entity in (first, second)))
                self.assertIn('m', first['points'] + second['points'])
                np.testing.assert_allclose(result.constraint_status.points['m'], [0, 3])
                np.testing.assert_allclose(result.constraint_status.points[name], [local.X, local.Y], atol=1e-6)
                first_arc, second_arc = [indexed_sketch_edges(tool, normal)[0][1] for tool in result.tools]
                self.assertAlmostEqual(first_arc.length, original.length * fraction)
                self.assertAlmostEqual(second_arc.length, original.length * (1 - fraction))
                self.assertAlmostEqual(first_arc.radius, original.radius)
                self.assertAlmostEqual(second_arc.radius, original.radius)

        parameters = sketch.parameters.copy()
        parameters['constraints'] = [{'kind': 'arc_radius', 'entities': [['a', 'b', 'm']], 'value': original.radius}]
        graph.edit(sketch.id, parameters=parameters)
        initial = graph.to_data()
        with self.assertRaisesRegex(ValueError, 'used by arc radius'):
            break_sketch_segment(graph, sketch.id, 0, 0, [0, 3])
        self.assertEqual(graph.to_data(), initial)

    def test_live_picker_marker_reuses_actor_click_and_single_undo(self):
        graph, sketch = self.rectangle()
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.parametric_graph = graph
        manager.start_history_sketch(sketch)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 12
        plotter.show(auto_close=False)
        manager.start_sketch_break()
        session = manager.sketch_modifier

        def move(world):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*world, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager._on_hover()

        move((0, 0, 0))
        actor = session.preview
        self.assertIsNotNone(actor)
        move((1, 0, 0))
        self.assertIs(session.preview, actor)
        np.testing.assert_allclose(actor.GetPosition(), [1, 0, 0], atol=.06)
        manager._on_click()
        new_point = manager.history_selection[1]
        self.assertTrue(new_point.startswith('break:'))
        broken = manager.history_edit_graph
        manager.stop_sketch_modifier()
        self.assertTrue(manager.undo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), graph.to_data())
        self.assertTrue(manager.redo_solid())
        self.assertEqual(manager.history_edit_graph.to_data(), broken.to_data())


if __name__ == '__main__':
    unittest.main()
