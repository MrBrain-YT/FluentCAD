import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pyvista as pv

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from UI.model.ActionManager import ActionManager
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_move import transform_sketch_selection


class SketchMoveTest(unittest.TestCase):
    def test_sketch_hover_and_rectangle_preselect_geometry_for_move_copy(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        constraint = {'kind': 'distance', 'entities': ['a', 'b'], 'value': 4}
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [4, 0], 'c': [4, 3], 'd': [0, 3], 'q': [2, 1], 'r': [7, 2.4]},
            'entities': [{'type': 'line', 'points': list('abcda')}], 'constraints': [constraint],
        }, plane.id)
        key, = FeatureGraph([plane, sketch]).results[sketch.id].profile_keys
        solid = Feature.create('Extrude', 'extrude', {'distance': 2, 'profile_key': key}, sketch.id)
        graph = FeatureGraph([plane, sketch, solid])
        plotter = pv.Plotter(off_screen=True, window_size=(620, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.history_edit_graph = manager.parametric_graph = graph
        manager.history_edit_id = sketch.id
        manager.activated_sketch_id = 1
        manager.sketchs_data[1] = {'sketch_func': []}
        manager.sketch_editing = True
        manager.render_history_sketch()
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 10
        plotter.show(auto_close=False)

        def pixel(x, y):
            renderer = plotter.renderer
            renderer.SetWorldPoint(x, y, 0., 1.)
            renderer.WorldToDisplay()
            return tuple(round(value) for value in renderer.GetDisplayPoint()[:2])

        interactor = plotter.iren.interactor
        interactor.SetEventPosition(*pixel(2, 1))
        manager._on_hover()
        self.assertEqual(manager.hover_target, ('point', 'q'))
        self.assertIsNotNone(manager.hover_actor)
        interactor.SetEventPosition(*pixel(2, 0))
        manager._on_hover()
        self.assertEqual(manager.hover_target, ('segment', (0, 0)))
        self.assertGreater(manager.hover_actor.GetMapper().GetInput().GetNumberOfLines(), 4)

        # The box crosses a curve even though no endpoint is inside.
        left, right = pixel(-1, .5), pixel(2.5, 1.6)
        manager.select_scene_rectangle(left, right, crossing=False)
        self.assertEqual(manager.history_selection_items, [('point', 'q')])
        manager.select_scene_rectangle(right, left, crossing=True)
        self.assertEqual(set(manager.history_selection_items), {('point', 'q'), ('entity', 0)})
        self.assertIsNone(manager.hover_actor)
        interactor.SetEventPosition(*pixel(7, 2.4))
        interactor.SetControlKey(1)
        manager._on_click()
        self.assertIn(('point', 'r'), manager.history_selection_items)
        manager._on_click()
        self.assertNotIn(('point', 'r'), manager.history_selection_items)
        interactor.SetControlKey(0)

        settings = [(6., 0.), 0., False]
        targets = set(manager.history_selection_items)
        manager.start_sketch_move(lambda: tuple(settings))
        session = manager.sketch_modifier
        self.assertEqual(set(session.selected), targets)
        self.assertIsNotNone(session.candidate)
        self.assertTrue(session.preview)
        self.assertAlmostEqual(graph.results[solid.id].center().X, 2)
        self.assertTrue(session.confirm())
        moved = manager.history_edit_graph
        self.assertAlmostEqual(moved.results[solid.id].center().X, 8)
        self.assertAlmostEqual(moved.results[solid.id].volume, 24)
        np.testing.assert_allclose(moved.results[sketch.id].constraint_status.points['q'], (8, 1))
        self.assertEqual(moved.features[1].parameters['constraints'], [constraint])

        # The same selection works in the open command and preserves the original on copy.
        settings[:] = [(-12., 0.), 0., True]
        manager.select_scene_rectangle(pixel(8.5, 1.6), pixel(5, .5), crossing=True)
        self.assertEqual(set(session.selected), targets)
        self.assertTrue(session.confirm())
        final = manager.history_edit_graph
        self.assertEqual(len(final.results[sketch.id].profiles), 2)
        self.assertAlmostEqual(final.results[solid.id].center().X, 8)
        self.assertEqual(len(final.features[1].parameters['constraints']), 2)

    def test_idle_new_sketch_can_preselect_recently_drawn_geometry(self):
        plotter = pv.Plotter(off_screen=True, window_size=(620, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        tool = SimpleNamespace(type='line', points=[np.array([-2., 0., 0.]), np.array([2., 0., 0.])],
                               is_construction=False, is_drawing=False, render_obj={'points': []})
        manager.activated_sketch_id = 1
        manager.sketchs_data[1] = {'sketch_func': [tool]}
        manager.sketch_editing = True
        manager.active_tool = tool
        manager.sketch_edge_actors.append(plotter.add_mesh(pv.Line((-2, 0, 0), (2, 0, 0))))
        plotter.view_xy()
        plotter.show(auto_close=False)
        width, height = plotter.ren_win.GetSize()
        manager.select_scene_rectangle((0, 0), (width, height), crossing=False)
        self.assertIsNone(manager.parametric_graph)
        self.assertTrue(manager.history_origin_is_new)
        self.assertEqual({kind for kind, _ in manager.history_selection_items}, {'point', 'entity'})
        manager.start_sketch_move(lambda: ((0., 2.), 0., False))
        self.assertIsNotNone(manager.sketch_modifier.candidate)
        self.assertTrue(manager.stop_sketch_modifier())
        self.assertEqual(len(manager.history_selection_items), 3)
        self.assertTrue(manager.cancel_pending_selection())
        self.assertEqual(manager.history_selection_items, [])

    def test_scene_move_and_copy_keep_constraints_and_rebuild_solids(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        constraint = {'kind': 'distance', 'entities': ['a', 'b'], 'value': 4}
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [4, 0], 'c': [4, 3], 'd': [0, 3]},
            'entities': [{'type': 'line', 'points': list('abcda')}], 'constraints': [constraint],
        }, plane.id)
        key, = FeatureGraph([plane, sketch]).results[sketch.id].profile_keys
        solid = Feature.create('Extrude', 'extrude', {'distance': 2, 'profile_key': key}, sketch.id)
        graph = FeatureGraph([plane, sketch, solid])
        plotter = pv.Plotter(off_screen=True, window_size=(620, 480))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.history_edit_graph = manager.parametric_graph = graph
        manager.history_edit_id = sketch.id
        manager.activated_sketch_id = 1
        manager.sketchs_data[1] = {'sketch_func': []}
        manager.sketch_editing = True
        manager.render_history_sketch()
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 10
        plotter.show(auto_close=False)
        settings = [(6., 0.), 90., False]
        manager.start_sketch_move(lambda: tuple(settings))
        session = manager.sketch_modifier

        def click(x, y):
            renderer = plotter.renderer
            renderer.SetWorldPoint(x, y, 0., 1.)
            renderer.WorldToDisplay()
            px, py, _ = renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(px), round(py))
            manager._on_hover()
            manager._on_click()

        click(2, 0)
        self.assertIsNotNone(session.candidate)
        self.assertTrue(session.preview)
        self.assertAlmostEqual(graph.results[solid.id].center().X, 2)
        self.assertTrue(session.confirm())
        moved = manager.history_edit_graph
        self.assertEqual(moved.results[sketch.id].profile_keys, (key,))
        self.assertAlmostEqual(moved.results[solid.id].center().X, 4.5)
        self.assertAlmostEqual(moved.results[solid.id].volume, 24)
        settings[:] = [(-8., 0.), 0., True]
        click(6, 2)
        self.assertTrue(session.confirm())
        manager.finish_history_sketch()
        saved = FeatureGraph.from_data(manager.parametric_graph.to_data())
        self.assertEqual(len(saved.results[sketch.id].profiles), 2)
        original, copied = saved.features[1].parameters['constraints']
        self.assertEqual(original, constraint)
        self.assertEqual(copied['value'], 4)
        self.assertNotEqual(copied['entities'], original['entities'])
        self.assertAlmostEqual(saved.results[solid.id].center().X, 4.5)
        copy_key = next(profile_key for profile_key in saved.results[sketch.id].profile_keys if profile_key != key)
        self.assertIsNotNone(copy_key)
        copy_solid = Feature.create('Copy Extrude', 'extrude', {'distance': 2, 'profile_key': copy_key}, sketch.id)
        both = FeatureGraph([*saved.features, copy_solid])
        self.assertAlmostEqual(both.results[copy_solid.id].center().X, -3.5)
        self.assertAlmostEqual(both.results[copy_solid.id].volume, 24)

    def test_rotation_conflicting_with_horizontal_constraint_is_transactional(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [4, 0]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
            'constraints': [{'kind': 'horizontal', 'entities': [['a', 'b']]}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        before = graph.to_data()
        for copy in (False, True):
            with self.assertRaises(ValueError):
                transform_sketch_selection(graph, sketch.id, [('entity', 0)], (3, 5), 45, copy)
        self.assertEqual(graph.to_data(), before)
