import math
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pyvista as pv

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from PySide6 import QtCore, QtTest, QtWidgets
from UI.main.sketch_dimension_editor import SketchDimensionEditor
from UI.main.content import LayoutManager
from UI.model.ActionManager import ActionManager
from UI.model.constraints import arc_center_radius
from UI.model.feature_graph import Feature, FeatureGraph
from UI.model.sketch_dimensions import DIMENSION_NAMES, dimension_annotation, dimension_from_selection, place_dimension, update_sketch_dimension


class SketchDimensionsTest(unittest.TestCase):
    def test_exact_input_roundtrips_as_dimensions_and_rebuilds_profiles(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'existing': [-12, 0]},
            'entities': [{'type': 'circle', 'center': 'existing', 'radius': 1}],
            'constraints': [{'kind': 'radius', 'entities': [['existing', '@circle:0']], 'value': 1}],
        }, plane.id)
        manager = ActionManager(None)
        manager.history_edit_id = sketch.id
        manager.history_edit_graph = FeatureGraph([plane, sketch])
        manager.activated_sketch_id = 1
        manager.active_center = np.zeros(3)
        manager.u_axis = np.array([1., 0., 0.])
        manager.v_axis = np.array([0., 1., 0.])
        manager.sketchs_data[1] = {'sketch_func': [
            SimpleNamespace(type='line', kind='rectangle', placed_precision={1: {'Width': '2+3', 'Height': 4.}},
                            points=[(5, 6, 0), (0, 6, 0), (0, 2, 0), (5, 2, 0), (5, 6, 0)]),
            SimpleNamespace(type='circle', placed_precision={1: {'Radius': 2.}},
                            points=[(20, 0, 0), (22, 0, 0)], center=(20, 0, 0), radius=2.),
            SimpleNamespace(type='line', placed_precision={1: {'Length': 3., 'Angle': 90.}},
                            points=[(8, 8, 0), (8, 11, 0)], is_construction=True),
        ]}
        merged = manager.merged_history_graph()
        result = merged.results[sketch.id]
        keys = {round(face.center().X): key for face, key in zip(result.profiles, result.profile_keys)}
        rectangle = Feature.create('Rectangle extrusion', 'extrude', {'distance': 2, 'profile_key': keys[2]}, sketch.id)
        circle = Feature.create('Circle extrusion', 'extrude', {'distance': 3, 'profile_key': keys[20]}, sketch.id)
        graph = FeatureGraph.from_data(FeatureGraph([*merged.features, rectangle, circle]).to_data())
        dimensions = graph.features[1].parameters['constraints']
        self.assertIn('2+3', [item.get('value') for item in dimensions])
        new_radius = next(item for item in dimensions if item['kind'] == 'radius' and item['value'] == 2.)
        self.assertEqual(new_radius['entities'][0][1], '@circle:2')
        self.assertAlmostEqual(graph.results[rectangle.id].volume, 40)
        self.assertAlmostEqual(graph.results[circle.id].volume, 12 * math.pi)
        values = {'horizontal_distance': '8', 'vertical_distance': '6', 'line_angle': '-30', 'distance': '5'}
        for index, dimension in enumerate(dimensions):
            kind = dimension['kind']
            if kind in values:
                graph = update_sketch_dimension(graph, sketch.id, dimension, values[kind], index)
            elif dimension == new_radius:
                graph = update_sketch_dimension(graph, sketch.id, dimension, '3', index)
        self.assertAlmostEqual(graph.results[rectangle.id].volume, 96)
        self.assertAlmostEqual(graph.results[circle.id].volume, 27 * math.pi)
        solved = graph.results[sketch.id].constraint_status
        self.assertAlmostEqual(solved.radii['@circle:0'], 1)
        angle = next(item for item in dimensions if item['kind'] == 'line_angle')
        a, b = [solved.points[name] for name in angle['entities'][0]]
        np.testing.assert_allclose(b - a, [5 * math.cos(math.pi / 6), -2.5])
        self.assertEqual(dimension_annotation({**angle, 'value': -30}, solved, {})[-1], '-30°')

    def test_viewport_creates_edits_and_cancels_dimension_on_extruded_profile(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        center = (0, 5)
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'c': list(center)}, 'entities': [{'type': 'circle', 'center': 'c', 'radius': 2}],
        }, plane.id)
        initial = FeatureGraph([plane, sketch], {'width': 3})
        key, = initial.results[sketch.id].profile_keys
        extrude = Feature.create('Extrude', 'extrude', {'distance': 2, 'profile_key': key}, sketch.id)
        scale = Feature.create('Scale', 'scale', {'factor': 2}, extrude.id)
        initial = FeatureGraph([plane, sketch, extrude, scale], initial.parameters)
        plotter = pv.Plotter(off_screen=True, window_size=(500, 400))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.history_edit_id, manager.history_edit_graph = sketch.id, initial
        manager.sketch_editing = True
        manager.activated_sketch_id = 1
        manager.sketchs_data[1] = {'sketch_func': []}
        manager.parametric_graph = initial
        manager.render_history_sketch()
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.camera.parallel_scale = 8
        plotter.show(auto_close=False)

        def point(world):
            renderer = plotter.renderer
            renderer.SetWorldPoint(*world, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            manager._on_hover()

        calls = []

        def edit(dimension, preview):
            calls.append(dimension['value'])
            text, radius = [('2 * width', 3), ('8', 4), ('10', 5)][len(calls) - 1]
            candidate = preview(text)
            state = candidate.results[sketch.id].constraint_status
            self.assertEqual(tuple(state.points['c']), center)
            self.assertAlmostEqual(state.radii['@circle:0'], radius)
            self.assertAlmostEqual(candidate.results[extrude.id].volume, 2 * math.pi * radius**2)
            self.assertAlmostEqual(candidate.results[extrude.id].center().Y, center[1])
            self.assertAlmostEqual(candidate.results[scale.id].volume, 16 * math.pi * radius**2)
            self.assertEqual(candidate.results[sketch.id].profile_keys, (key,))
            self.assertAlmostEqual(initial.results[extrude.id].volume, 8 * math.pi)
            return candidate if len(calls) < 3 else None

        point((0, center[1] + 2, 0))
        manager._on_click()
        manager.start_sketch_dimension('auto', edit)
        self.assertEqual(manager.sketch_modifier.pending['kind'], 'diameter')
        preview = tuple(manager.sketch_modifier.preview)
        label_anchor = manager.sketch_modifier.dimension_actors.label_anchor
        with patch.object(plotter, 'render', wraps=plotter.render) as render:
            point((4, center[1] + 3, 0))
            render.assert_called_once()
            point((4, center[1] + 3, 0))  # same pixel needs no second frame
            render.assert_called_once()
        self.assertEqual(tuple(manager.sketch_modifier.preview), preview)
        self.assertIs(manager.sketch_modifier.dimension_actors.label_anchor, label_anchor)
        np.testing.assert_allclose(label_anchor.GetValue(), [4, center[1] + 3, 0], atol=.05)
        self.assertEqual(preview[1].GetInput().strip(), '⌀4')
        self.assertEqual(calls, [])
        manager._on_click()
        self.assertAlmostEqual(manager.history_edit_graph.results[extrude.id].volume, 18 * math.pi)
        for _ in range(2):
            point(manager.history_dimension_labels[0][0])
            manager._on_click()
        self.assertEqual(calls, [4, '2 * width', 8])
        self.assertAlmostEqual(manager.history_edit_graph.results[extrude.id].volume, 32 * math.pi)
        self.assertAlmostEqual(manager.parametric_graph.results[extrude.id].volume, 8 * math.pi)
        manager.finish_history_sketch()
        self.assertIsNone(manager.sketch_modifier)
        self.assertAlmostEqual(manager.parametric_graph.results[extrude.id].volume, 32 * math.pi)
        self.assertAlmostEqual(manager.parametric_graph.results[scale.id].volume, 256 * math.pi)
        restored = FeatureGraph.from_data(manager.parametric_graph.to_data())
        self.assertAlmostEqual(restored.results[extrude.id].volume, 32 * math.pi)
        self.assertEqual(tuple(restored.results[sketch.id].constraint_status.points['c']), center)
        self.assertIn('placement', restored.features[1].parameters['constraints'][0])

    def test_preselected_point_pair_and_segments_enter_placement_directly(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [4, 0], 'c': [4, 3]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c']}],
        }, plane.id)
        plotter = pv.Plotter(off_screen=True, window_size=(500, 400))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.history_edit_graph = FeatureGraph([plane, sketch])
        manager.history_edit_id = sketch.id
        manager.sketch_editing = True
        manager.activated_sketch_id = 1
        manager.sketchs_data[1] = {'sketch_func': []}
        manager.render_history_sketch()

        cases = [('distance', [('point', 'a'), ('point', 'c')], [], ['a', 'c'], 5),
                 ('angle', [('entity', 0)], [(0, 0), (0, 1)], [['a', 'b'], ['b', 'c']], 90),
                 ('auto', [('entity', 0)], [(0, 0), (0, 1)], [['a', 'b'], ['b', 'c']], 90)]
        for mode, selection, segments, entities, value in cases:
            with self.subTest(mode=mode):
                manager.set_history_selection(selection, segments=segments)
                manager.start_sketch_dimension(mode, lambda *_: self.fail('Unexpected value dialog'))
                session = manager.sketch_modifier
                self.assertEqual(session.pending['entities'], entities)
                self.assertAlmostEqual(session.pending['value'], value)
                self.assertEqual(len(session.preview), 2)
                manager.stop_sketch_modifier()

        manager.set_history_selection([('point', 'b')])
        manager.start_sketch_dimension('distance', lambda *_: self.fail('Unexpected value dialog'))
        session = manager.sketch_modifier
        self.assertIsNone(session.pending)
        self.assertEqual(session.first, ('point', ('b',)))
        self.assertEqual(len(session.preview), 1)

    def test_rotated_plane_click_selects_quadrant_and_radius_but_label_stays_centered(self):
        plane = Feature.create('Plane', 'datum_plane', {'origin': [7, 9, 2], 'normal': [0, 1, 0]})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [-5, 0], 'b': [0, 0], 'c': [0, -4]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c']}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 450))
        self.addCleanup(plotter.close)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch.id, draft_graph=graph)
        manager.set_history_selection([('entity', 0)], segments=[(0, 0), (0, 1)])
        plotter.show(auto_close=False)
        placed = []

        def accept(dimension, preview):
            placed.append(dimension['placement'])
            return preview(str(dimension['value']))

        manager.start_sketch_dimension('angle', accept)
        session = manager.sketch_modifier
        renderer = plotter.renderer

        for expected in ([4., -1.], [-1., 5.], [7., 4.], [-4., -1.]):
            world = manager.get_global_pos_in_sketch(expected)
            renderer.SetWorldPoint(*world, 1.)
            renderer.WorldToDisplay()
            x, y, _ = renderer.GetDisplayPoint()
            plotter.iren.interactor.SetEventPosition(round(x), round(y))
            session.hover()
            bisector = np.sign(expected) * np.linalg.norm(expected) / np.sqrt(2.)
            np.testing.assert_allclose(session.dimension_actors.label[0],
                                       manager.get_global_pos_in_sketch(bisector), atol=.09)

        self.assertTrue(session.apply())
        np.testing.assert_allclose(placed[0], [-4, -1], atol=.09)
        rendered, _ = manager.history_dimension_labels[0]
        centered = np.sign(placed[0]) * np.linalg.norm(placed[0]) / np.sqrt(2.)
        np.testing.assert_allclose(rendered, manager.get_global_pos_in_sketch(centered), atol=1e-9)

    def test_linear_and_angular_labels_follow_their_placed_sketch_coordinates(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [-5, 0], 'b': [0, 0], 'c': [0, -4]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c']}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        state = graph.results[sketch.id].constraint_status
        lines = [('line', ('a', 'b')), ('line', ('b', 'c'))]
        dimension = dimension_from_selection('angle', lines, state)
        for placement in ([6., -1.], [-1., 5.], [8., 4.], [-7., -3.]):
            with self.subTest(placement=placement):
                placed = {**dimension, 'placement': placement}
                anchor, paths, label = dimension_annotation(placed, state, {})
                np.testing.assert_array_equal(anchor, placement)
                self.assertEqual(label, '-90°')
                ray_start, ray_end = paths[1][0], paths[1][-1]
                self.assertAlmostEqual(np.dot(ray_start, ray_end), 0.)
                np.testing.assert_allclose(paths[3][0], placement, atol=1e-8)
                candidate = update_sketch_dimension(graph, sketch.id, placed, '-90')
                restored = FeatureGraph.from_data(candidate.to_data())
                saved = restored.features[1].parameters['constraints'][0]
                self.assertEqual(saved['placement'], placement)
                np.testing.assert_array_equal(dimension_annotation(
                    saved, restored.results[sketch.id].constraint_status, {})[0], placement)

        linear = dimension_from_selection('distance', lines[:1], state)
        anchor, paths, _ = dimension_annotation({**linear, 'placement': [7., 2.]}, state, {})
        np.testing.assert_array_equal(anchor, [7., 2.])
        np.testing.assert_array_equal(paths[1][-1], anchor)

    def test_pointer_selects_each_acute_or_obtuse_sector_and_keeps_real_value(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [-5, 0], 'b': [0, 0], 'c': [2, -2]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c']}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        state = graph.results[sketch.id].constraint_status
        raw = dimension_from_selection('angle', [('line', ('a', 'b')), ('line', ('b', 'c'))], state)
        for degrees, expected in ((-22, -45), (67, 135), (158, -45), (247, 135)):
            with self.subTest(degrees=degrees):
                placement = 3. * np.array([math.cos(math.radians(degrees)), math.sin(math.radians(degrees))])
                placed = place_dimension(raw, state, placement)
                self.assertAlmostEqual(placed['value'], expected)
                anchor, paths, label = dimension_annotation(placed, state, {})
                np.testing.assert_allclose(anchor, paths[1][16], atol=1.e-8)
                np.testing.assert_allclose(paths[3][0], anchor, atol=1.e-8)
                self.assertAlmostEqual(np.linalg.norm(anchor), np.linalg.norm(placement))
                old_style = {key: value for key, value in placed.items() if key != 'centered_angle_label'}
                np.testing.assert_allclose(dimension_annotation(old_style, state, {})[0], placement)
                self.assertEqual(label, f'{expected}°')
                candidate = update_sketch_dimension(graph, sketch.id, placed, str(expected - 5))
                restored = FeatureGraph.from_data(candidate.to_data())
                saved = restored.features[1].parameters['constraints'][0]
                label_anchor, guides, text = dimension_annotation(
                    saved, restored.results[sketch.id].constraint_status, {})
                self.assertEqual(text, f'{expected - 5}°')
                self.assertTrue(saved['centered_angle_label'])
                np.testing.assert_allclose(label_anchor, guides[1][16], atol=1.e-8)

    def test_rendered_dimension_uses_neutral_ink_and_centered_readout(self):
        from UI.model.sketch_dimension_session import DimensionActors
        plotter = pv.Plotter(off_screen=True, window_size=(300, 240))
        self.addCleanup(plotter.close)
        manager = SimpleNamespace(plotter=plotter, get_global_pos_in_sketch=lambda p: [*p, 0.])
        plotter.set_background('#354454')
        actors = DimensionActors(manager, ([.3, .2], [([0., 0.], [.3, .2])], '12'))
        plotter.view_xy()
        plotter.enable_parallel_projection()
        plotter.show(auto_close=False)
        actors.actors[0].SetVisibility(False)  # isolate text and its own background prop
        plotter.render()
        pixels = plotter.screenshot()
        x, y = actors.label_anchor.GetComputedDisplayValue(plotter.renderer)
        rows, columns = np.indices(pixels.shape[:2])
        local = (abs(columns - x) <= 23) & (abs((pixels.shape[0] - 1 - rows) - y) <= 15)
        ink = np.all(pixels[..., :3] > 170, axis=2) & local
        rows, columns = np.where(ink)
        self.assertGreater(len(rows), 8)
        self.assertAlmostEqual((columns.min() + columns.max()) / 2, x, delta=4)
        self.assertAlmostEqual(pixels.shape[0] - 1 - (rows.min() + rows.max()) / 2, y, delta=4)
        text = actors.actors[1].GetTextProperty()
        np.testing.assert_allclose(text.GetBackgroundColor(), plotter.renderer.GetBackground())
        self.assertLess(text.GetBackgroundOpacity(), 1.)
        self.assertEqual(actors.actors[0].GetProperty().GetLineWidth(), 1.)

    def test_vertical_dimension_has_arrows_and_rotated_hit_target(self):
        from UI.model.sketch_dimension_session import DimensionActors, dimension_label_at
        plotter = pv.Plotter(off_screen=True, window_size=(400, 300))
        self.addCleanup(plotter.close)
        plotter.set_background('#f7f7f7')
        plotter.view_xy()
        plotter.enable_parallel_projection()
        manager = SimpleNamespace(plotter=plotter, get_global_pos_in_sketch=lambda p: [*p, 0.])
        annotation = (
            [1., 2.], [([0, 0], [1, 0]), ([1, 0], [1, 0], [1, 4], [1, 4]), ([0, 4], [1, 4])],
            '12.30',
        )
        actors = DimensionActors(manager, annotation, kind='vertical_distance')
        manager.history_dimension_labels = {0: actors.label}
        manager.history_dimension_text = {0: actors.actors[1]}
        plotter.show(auto_close=False)
        text = actors.actors[1].GetTextProperty()
        self.assertAlmostEqual(abs(text.GetOrientation()), 90.)
        self.assertLess(max(text.GetColor()), .25)
        self.assertEqual(len(actors.mesh.faces), 8)  # two triangular arrowheads
        self.assertEqual(actors.mesh.n_verts, 0)  # no stray dots on leader endpoints
        x, y = actors.label_anchor.GetComputedDisplayValue(plotter.renderer)
        self.assertEqual(dimension_label_at(manager, cursor=(x, y + 22)), 0)
        self.assertIsNone(dimension_label_at(manager, cursor=(x + 22, y)))

    def test_dimension_arrow_reprojects_in_place_after_zoom(self):
        from UI.model.sketch_dimension_session import DimensionProjection
        plotter = pv.Plotter(off_screen=True, window_size=(400, 300))
        self.addCleanup(plotter.close)
        plotter.view_xy()
        plotter.enable_parallel_projection()
        manager = SimpleNamespace(plotter=plotter, get_global_pos_in_sketch=lambda p: [*p, 0.],
                                  history_selection_items=[], hover_target=None,
                                  _style_history_annotation=lambda *_args, **_kwargs: None)
        layer = DimensionProjection(manager)
        self.addCleanup(layer.close)
        annotation = (
            [1., 2.], [([0, 0], [1, 0]), ([1, 0], [1, 0], [1, 4], [1, 4]), ([0, 4], [1, 4])], '4',
        )
        actors, _ = layer.add(0, annotation, 'vertical_distance')
        dimension = layer.dimensions[0][0]
        plotter.show(auto_close=False)
        for scale in (4., 1.):
            plotter.camera.parallel_scale = scale
            plotter.render()
            _, i, j, k = dimension.mesh.faces[:4]
            pts = dimension.mesh.points
            renderer = plotter.renderer

            def project(world):
                renderer.SetWorldPoint(*world, 1.)
                renderer.WorldToDisplay()
                return np.array(renderer.GetDisplayPoint()[:2])
            tip, base = project(pts[i]), project((pts[j] + pts[k]) / 2)
            self.assertAlmostEqual(np.linalg.norm(tip - base), 7., delta=.3)
            self.assertEqual(dimension.actors, actors)

    def test_line_point_and_arc_dimension_types(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [0, 0], 'b': [4, 0], 'c': [4, 3], 'm': [6, 1.5]},
            'entities': [{'type': 'line', 'points': ['a', 'b', 'c']},
                         {'type': 'arc', 'points': ['b', 'c', 'm']}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        state = graph.results[sketch.id].constraint_status
        lines = [('line', ('a', 'b')), ('line', ('b', 'c'))]
        points = [('point', ('a',)), ('point', ('c',))]
        cases = [('auto', lines[:1], 'distance', 4, '6'),
                 ('auto', points, 'distance', 5, '7'),
                 ('horizontal_distance', points, 'horizontal_distance', 4, '6'),
                 ('vertical_distance', points, 'vertical_distance', 3, '4'),
                 ('angle', lines, 'angle', 90, '65'),
                 ('diameter', [('arc', ('b', 'c', 'm'))], 'arc_diameter', 3.125, '4')]
        for mode, selected, kind, measured, value in cases:
            with self.subTest(kind=kind, selected=selected):
                dimension = dimension_from_selection(mode, selected, state)
                self.assertEqual(dimension['kind'], kind)
                self.assertAlmostEqual(dimension['value'], measured)
                rebuilt = update_sketch_dimension(graph, sketch.id, dimension, value)
                new_state = rebuilt.results[sketch.id].constraint_status
                self.assertAlmostEqual(dimension_from_selection(mode, selected, new_state)['value'], float(value), places=5)
                annotation = dimension_annotation(rebuilt.features[1].parameters['constraints'][0], new_state, {})
                self.assertIn(value, annotation[2])
        with self.assertRaisesRegex(ValueError, 'positive'):
            update_sketch_dimension(graph, sketch.id, dimension_from_selection('auto', lines[:1], state), '0')
        self.assertNotIn('constraints', graph.features[1].parameters)

    def test_length_angle_and_arc_radius_preserve_the_geometry_pose(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        arc_center = np.array([41., 25.])
        arc_dirs = np.array([[1., 0.], [0., 1.], [math.sqrt(.5), math.sqrt(.5)]])
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [12, 24], 'b': [16, 27], 'p': [22, 21], 'q': [27, 21], 'r': [27, 25],
                       **dict(zip(('s', 'e', 'm'), (arc_center + 4 * arc_dirs).tolist()))},
            'entities': [{'type': 'line', 'points': ['a', 'b']},
                         {'type': 'line', 'points': ['p', 'q', 'r']},
                         {'type': 'arc', 'points': ['s', 'e', 'm']}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch], {'arc_size': 8})
        state = graph.results[sketch.id].constraint_status

        def check_pose(candidate, length, angle, radius):
            points = candidate.results[sketch.id].constraint_status.points
            np.testing.assert_allclose((points['a'] + points['b']) / 2, [14, 25.5], atol=1e-8)
            np.testing.assert_allclose(points['b'] - points['a'], length * np.array([.8, .6]), atol=1e-8)
            np.testing.assert_allclose(points['p'], [22, 21], atol=1e-8)
            np.testing.assert_allclose(points['q'], [27, 21], atol=1e-8)
            np.testing.assert_allclose(points['r'] - points['q'],
                                       4 * np.array([math.cos(math.radians(angle)), math.sin(math.radians(angle))]),
                                       atol=1e-8)
            arc_points = np.asarray([points[name] for name in ('s', 'e', 'm')])
            center, measured_radius = arc_center_radius(*arc_points)
            np.testing.assert_allclose(center, arc_center, atol=1e-8)
            self.assertAlmostEqual(measured_radius, radius)
            np.testing.assert_allclose((arc_points - center) / radius, arc_dirs, atol=1e-8)

        selections = [('distance', [('line', ('a', 'b'))]),
                      ('angle', [('line', ('p', 'q')), ('line', ('q', 'r'))]),
                      ('radius', [('arc', ('s', 'e', 'm'))])]
        dimensions = [dimension_from_selection(mode, selection, state) for mode, selection in selections]
        current = graph
        for dimension, value in zip(dimensions, ('10', '35', '7')):
            current = update_sketch_dimension(current, sketch.id, dimension, value)
        check_pose(current, 10, 35, 7)

        for index, (dimension, value) in enumerate(zip(dimensions, ('8', '120', 'arc_size'))):
            current = update_sketch_dimension(current, sketch.id, dimension, value, index=index)
        check_pose(current, 8, 120, 8)
        restored = FeatureGraph.from_data(current.to_data())
        restored.set_parameters({'arc_size': 6})
        check_pose(restored, 8, 120, 6)

    def test_arc_radius_preserves_fixed_endpoints_when_the_center_must_move(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Arc', 'planar_sketch', {
            'points': {'a': [14, 20], 'b': [10, 24], 'm': [12.828427, 22.828427]},
            'entities': [{'type': 'arc', 'points': ['a', 'b', 'm']}],
            'constraints': [{'kind': 'fixed', 'entities': ['a'], 'value': [14, 20]},
                            {'kind': 'fixed', 'entities': ['b'], 'value': [10, 24]}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        dimension = {'kind': 'arc_radius', 'entities': [['a', 'b', 'm']]}
        resized = update_sketch_dimension(graph, sketch.id, dimension, '7')
        points = resized.results[sketch.id].constraint_status.points
        np.testing.assert_allclose(points['a'], [14, 20], atol=1e-8)
        np.testing.assert_allclose(points['b'], [10, 24], atol=1e-8)
        _, radius = arc_center_radius(*(points[name] for name in ('a', 'b', 'm')))
        self.assertAlmostEqual(radius, 7)

    def test_axis_dimensions_keep_perpendicular_coordinates_with_curve_constraints(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        original = np.array([[13., 24.], [19., 28.]])
        for mode, axis in (('horizontal_distance', 0), ('vertical_distance', 1)):
            with self.subTest(mode=mode):
                sketch = Feature.create('Sketch', 'planar_sketch', {
                    'points': {'a': original[0].tolist(), 'b': original[1].tolist(),
                               'c': [10, 20], 'd': [16, 24]},
                    'entities': [{'type': 'line', 'points': ['a', 'b']},
                                 {'type': 'circle', 'center': 'c', 'radius': 5},
                                 {'type': 'circle', 'center': 'd', 'radius': 5}],
                    'constraints': [
                        {'kind': 'point_on_circle', 'entities': ['a', ['c', '@circle:1']]},
                        {'kind': 'point_on_circle', 'entities': ['b', ['d', '@circle:2']]},
                    ],
                }, plane.id)
                graph = FeatureGraph([plane, sketch], {'span': 10})
                state = graph.results[sketch.id].constraint_status
                dimension = dimension_from_selection(mode, [('point', ('a',)), ('point', ('b',))], state)
                created = update_sketch_dimension(graph, sketch.id, dimension, 'span')
                updated = update_sketch_dimension(created, sketch.id, dimension, '-2', index=2)
                for candidate, value in ((created, 10), (FeatureGraph.from_data(updated.to_data()), -2)):
                    solved = candidate.results[sketch.id].constraint_status
                    coords = np.asarray([solved.points['a'], solved.points['b']])
                    np.testing.assert_array_equal(coords[:, 1 - axis], original[:, 1 - axis])
                    self.assertAlmostEqual(coords[1, axis] - coords[0, axis], value)
                    self.assertEqual(solved.degrees_of_freedom, 7)
                    self.assertEqual(solved.status, 'underconstrained')
                    for point, center, index in (('a', 'c', 1), ('b', 'd', 2)):
                        self.assertAlmostEqual(np.linalg.norm(solved.points[point] - solved.points[center]),
                                               solved.radii[f'@circle:{index}'])
                other_mode = 'vertical_distance' if axis == 0 else 'horizontal_distance'
                both = update_sketch_dimension(created, sketch.id, {**dimension, 'kind': other_mode}, '12')
                edited = update_sketch_dimension(both, sketch.id, dimension, '-2', index=2)
                for name in ('a', 'b'):
                    self.assertEqual(edited.results[sketch.id].constraint_status.points[name][1 - axis],
                                     both.results[sketch.id].constraint_status.points[name][1 - axis])

    def test_axis_dimension_can_move_perpendicular_when_a_fixed_length_requires_it(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [10, 20], 'b': [13, 24]},
            'entities': [{'type': 'line', 'points': ['a', 'b']}],
            'constraints': [{'kind': 'fixed', 'entities': ['a'], 'value': [10, 20]},
                            {'kind': 'distance', 'entities': ['a', 'b'], 'value': 5}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        dimension = {'kind': 'horizontal_distance', 'entities': ['a', 'b']}
        resized = update_sketch_dimension(graph, sketch.id, dimension, '4')
        points = resized.results[sketch.id].constraint_status.points
        np.testing.assert_allclose(points['a'], [10, 20], atol=1e-8)
        np.testing.assert_allclose(points['b'], [14, 23], atol=1e-8)

    def test_length_edit_preserves_a_coincident_joint_and_neighboring_segment(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'a': [10, 20], 'b': [15, 20], 'c': [10, 20], 'd': [10, 27]},
            'entities': [{'type': 'line', 'points': ['a', 'b']},
                         {'type': 'line', 'points': ['c', 'd']}],
            'constraints': [{'kind': 'coincident', 'entities': ['a', 'c']},
                            {'kind': 'distance', 'entities': ['a', 'b'], 'value': 5}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        dimension = sketch.parameters['constraints'][1]
        resized = update_sketch_dimension(graph, sketch.id, dimension, '8', index=1)
        self.assertEqual(resized.features[1].parameters['constraints'][0], sketch.parameters['constraints'][0])
        points = resized.results[sketch.id].constraint_status.points
        expected = {'a': [10, 20], 'b': [18, 20], 'c': [10, 20], 'd': [10, 27]}
        for name, coordinate in expected.items():
            np.testing.assert_array_equal(points[name], coordinate)

    def _dimension_canvas(self, plotter):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.app = app
        window = QtWidgets.QWidget()
        self.addCleanup(window.close)
        window.resize(*plotter.window_size)
        window.renderer, window.ren_win = plotter.renderer, plotter.ren_win
        window.setFocusPolicy(QtCore.Qt.StrongFocus)
        window.show()
        window.activateWindow()
        app.processEvents()
        return window

    def test_every_dimension_uses_a_nonmodal_editor_on_the_annotation(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        window = self._dimension_canvas(plotter)
        editor = SketchDimensionEditor(window)
        plotter.show(auto_close=False)
        plotter.renderer.SetWorldPoint(0., 0., 0., 1.)
        plotter.renderer.WorldToDisplay()
        x, y, _ = plotter.renderer.GetDisplayPoint()
        for kind in DIMENSION_NAMES:
            with self.subTest(kind=kind):
                finish = []
                editor.begin({'kind': kind, 'value': 12}, lambda value, **_: value,
                             finish.append, lambda: [0., 0., 0.])
                self.assertIsNone(self.app.activeModalWidget())
                self.assertIs(editor.parentWidget(), window)
                center = editor.field.mapTo(window, editor.field.rect().center())
                self.assertAlmostEqual(center.x(), x, delta=2)
                self.assertAlmostEqual(center.y(), window.height() - y, delta=2)
                self.assertEqual(editor.field.selectedText(), '12')
                QtTest.QTest.keyClick(editor.field, QtCore.Qt.Key_Return)
                self.assertEqual(finish, ['12'])
                self.assertFalse(editor.active)

    def test_inline_editor_follows_rendered_anchor_without_resolving_or_resizing_on_typing(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        window = self._dimension_canvas(plotter)
        editor = SketchDimensionEditor(window)
        plotter.show(auto_close=False)
        calls, done = [], []
        anchor = [0., 0., 0.]

        def build(value, **_):
            calls.append(value)
            return value

        editor.begin({'kind': 'angle', 'value': 12}, build, done.append, lambda: anchor)
        width = editor.field.width()
        camera = plotter.camera
        camera.Azimuth(28.)
        anchor[0] = .2
        plotter.render()
        for _ in range(3):
            self.app.processEvents()
        from UI.main.sketch_precision_editor import viewport_position

        expected = viewport_position(window, anchor)
        self.assertIsNotNone(expected)
        center = editor.field.mapTo(window, editor.field.rect().center())
        self.assertAlmostEqual(center.x(), expected[0], delta=2)
        self.assertAlmostEqual(center.y(), expected[1], delta=2)
        self.assertEqual(calls, ['12'])
        self.assertEqual(editor.field.selectedText(), '12')
        editor.field.setText('7')
        self.app.processEvents()
        self.assertEqual(editor.field.width(), width)
        self.assertEqual(calls, ['12'])
        editor.cancel()
        self.assertIsNone(editor._render_hook)
        self.assertEqual(done, [None])

    def test_angular_editor_is_placed_before_show_and_long_formula_keeps_geometry(self):
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        window = self._dimension_canvas(plotter)
        plotter.show(auto_close=False)
        from UI.main.sketch_precision_editor import viewport_position

        at_first_show = []
        calls = []

        class Editor(SketchDimensionEditor):
            def showEvent(self, event):
                at_first_show.append(self.field.mapTo(window, self.field.rect().center()))
                super().showEvent(event)

        editor = Editor(window)

        def preview(value, **_):
            calls.append(value)
            return value

        expected = viewport_position(window, (0., 0., 0.))
        editor.begin({'kind': 'angle', 'value': 35}, preview, lambda _: None, lambda: (0., 0., 0.))
        self.assertIsNotNone(expected)
        self.assertEqual(len(at_first_show), 1)
        self.assertAlmostEqual(at_first_show[0].x(), expected[0], delta=2)
        self.assertAlmostEqual(at_first_show[0].y(), expected[1], delta=2)
        initial_width = editor.field.width()
        initial_position = editor.pos()
        formula = '30 + 2 + 3 + 4 + 5 + 6 + 7 + 8 + 9 + 1'
        editor.field.setText(formula)
        self.assertEqual(calls, ['35'])
        editor.timer.timeout.emit()
        self.assertEqual(calls, ['35', formula])
        self.assertEqual(editor.field.width(), initial_width)
        self.assertEqual(editor.pos(), initial_position)
        self.assertTrue(editor.active)
        self.assertEqual(editor.field.text(), formula)
        editor.cancel()

    def test_new_dimension_placement_accepts_localized_value_and_reference_name(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'o': [0, 0]}, 'entities': [{'type': 'circle', 'center': 'o', 'radius': 2.}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch])
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        window = self._dimension_canvas(plotter)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch.id, draft_graph=graph)
        manager.document_units = 'cm'
        plotter.show(auto_close=False)
        owner = LayoutManager.__new__(LayoutManager)
        owner.plotter, owner.action_manager = window, manager
        owner.sketch_dimension_editor = editor = SketchDimensionEditor(window)
        manager.set_history_selection([('entity', 0)])
        manager.start_sketch_dimension('diameter', inline=owner.start_inline_dimension_input)
        layer = manager.sketch_modifier
        draft = manager.history_edit_graph
        self.assertIsNotNone(layer.pending)
        renderer = plotter.renderer
        renderer.SetWorldPoint(3., 1., 0., 1.)
        renderer.WorldToDisplay()
        x, y, _ = renderer.GetDisplayPoint()
        plotter.iren.interactor.SetEventPosition(round(x), round(y))
        layer.hover()
        manager._on_click()
        self.assertTrue(editor.active)
        self.assertEqual(editor.field.text(), '0.4')
        self.assertIs(manager.history_edit_graph, draft)
        editor.field.setText('0,5 см + 1 мм')
        QtTest.QTest.keyClick(editor.field, QtCore.Qt.Key_Return)
        self.assertAlmostEqual(manager.history_edit_graph.results[sketch.id].constraint_status.radii['@circle:0'], 3.)
        self.assertEqual(manager.history_edit_graph.features[1].parameters['constraints'][0]['value'], '0.5 cm + 1 mm')
        manager.stop_sketch_modifier()
        self.assertTrue(manager.toggle_history_dimension_mode(0))
        self.assertTrue(owner.edit_scene_dimension(index=0, name=True))
        editor.field.setText('actual_diameter')
        QtTest.QTest.keyClick(editor.field, QtCore.Qt.Key_Return)
        self.assertEqual(manager.history_edit_graph.features[1].parameters['constraints'][0]['parameter_name'],
                         'actual_diameter')
        self.assertTrue(manager.history_edit_graph.features[1].parameters['constraints'][0]['driven'])

    def test_double_click_dimension_edits_model_and_escape_rolls_preview_back(self):
        plane = Feature.create('Plane', 'datum_plane', {})
        sketch = Feature.create('Sketch', 'planar_sketch', {
            'points': {'o': [0, 0]},
            'entities': [{'type': 'circle', 'center': 'o', 'radius': 2.}],
            'constraints': [{'kind': 'diameter', 'entities': [['o', '@circle:0']],
                             'value': 4., 'placement': [3., 1.]}],
        }, plane.id)
        graph = FeatureGraph([plane, sketch], {'width': 3.})
        plotter = pv.Plotter(off_screen=True, window_size=(600, 400))
        self.addCleanup(plotter.close)
        window = self._dimension_canvas(plotter)
        manager = ActionManager(plotter)
        manager.start_history_sketch(sketch.id, draft_graph=graph)
        plotter.show(auto_close=False)
        owner = LayoutManager.__new__(LayoutManager)
        owner.plotter, owner.action_manager = window, manager
        owner.sketch_dimension_editor = editor = SketchDimensionEditor(window)
        owner.scene_selection = SimpleNamespace(_display_point=lambda p: (p.x(), p.y()))

        def start():
            world, _ = manager.history_dimension_labels[0]
            plotter.renderer.SetWorldPoint(*world, 1.)
            plotter.renderer.WorldToDisplay()
            x, y, _ = plotter.renderer.GetDisplayPoint()
            self.assertTrue(owner.edit_dimension_at(QtCore.QPointF(x, y)))
            self.assertTrue(editor.active)
            self.assertFalse(manager.history_dimension_text[0].GetVisibility())
            self.assertIsNone(self.app.activeModalWidget())

        start()
        editor.field.setText('bad')
        QtTest.QTest.keyClick(editor.field, QtCore.Qt.Key_Return)
        self.assertTrue(editor.active)
        self.assertFalse(editor.error.isHidden())
        editor.field.setText('2 * width')
        editor.timer.timeout.emit()
        self.assertIs(manager.history_edit_graph, graph)
        QtTest.QTest.keyClick(editor.field, QtCore.Qt.Key_Escape)
        self.assertIsNone(manager.sketch_modifier)
        self.assertIs(manager.history_edit_graph, graph)
        self.assertTrue(manager.history_dimension_text[0].GetVisibility())

        start()
        editor.field.setText('2 * width')
        QtTest.QTest.keyClick(editor.field, QtCore.Qt.Key_Return)
        self.assertFalse(editor.active)
        self.assertIsNone(manager.sketch_modifier)
        self.assertEqual(manager.history_edit_graph.features[1].parameters['constraints'][0]['value'], '2 * width')
        self.assertAlmostEqual(manager.history_edit_graph.results[sketch.id].constraint_status.radii['@circle:0'], 3.)
        self.assertTrue(manager.undo_solid())
        self.assertAlmostEqual(manager.history_edit_graph.results[sketch.id].constraint_status.radii['@circle:0'], 2.)
